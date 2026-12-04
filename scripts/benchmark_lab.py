#!/usr/bin/env python3
"""Run a bounded workload-level cgroup v2 laboratory for XYNOOS HyperCore.

The default profile constrains a workload cgroup to 384 MiB and four CPUs; it
does not establish a 4 GiB memory-constrained guest. Baseline A/B labels are
retained for historical output shape, but this harness does not switch their
system configuration, so A/B effectiveness comparisons remain inconclusive.
Candidates C/D run the observe-only/advisory daemon. Candidates E use the
benchmark-only `xynoos-bench workload-lease` library path, not production daemon
authorization or adaptive wiring. Candidate F (HyperMemory application-owned
storage) is measured separately with `xynoos-bench hypermemory-app-bench`.

NEVER run on the developer's physical laptop; this is for disposable CI runners.
"""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import signal
import selectors
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import http.server
import urllib.request

ACTIVE_PROCESSES = set()
BROWSER_HTML = b'''<!doctype html><html><head><title>XYNOOS Bench</title></head><body>
<button id="interaction">Update</button><div id="out"></div>
<script>
let s=0; for(let i=0;i<50000;i++){s+=i%17;}
let completed=0; const button=document.getElementById("interaction");
button.addEventListener("click",()=>{completed++;const node=document.createElement("span");node.textContent=String(completed);document.body.appendChild(node);});
const start=performance.now(); for(let i=0;i<60;i++){button.click();}
const elapsed=performance.now()-start;
document.getElementById("out").textContent="ok:"+s+";tasks:"+completed+";interaction_ms:"+elapsed.toFixed(3);
</script></body></html>'''
BROWSER_EXPECTED_MARKER = b"ok:399979;tasks:60;interaction_ms:"


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def read_int(path):
    value = read_text(path)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def counter_delta(before, after):
    return {
        key: max(0, value - before.get(key, 0))
        for key, value in after.items()
        if key in before
    }


def psi_delta(before, after, kind="some"):
    if not before or not after:
        return None
    return max(0, after.get(kind, {}).get("total", 0) - before.get(kind, {}).get("total", 0))


def parse_psi(path):
    txt = read_text(path)
    if not txt:
        return None
    out = {}
    for line in txt.splitlines():
        parts = line.split()
        if not parts:
            continue
        kind = parts[0]
        vals = {}
        for kv in parts[1:]:
            if "=" in kv:
                k, v = kv.split("=", 1)
                vals[k] = float(v) if k != "total" else int(v)
        out[kind] = vals
    return out


def parse_vmstat():
    txt = read_text("/proc/vmstat")
    if not txt:
        return {}
    res = {}
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("pswpin", "pswpout", "pgmajfault", "pgfault"):
            res[parts[0]] = int(parts[1])
    return res


def parse_cgroup_events(cg_dir):
    txt = read_text(Path(cg_dir) / "memory.events")
    res = {}
    if txt:
        for line in txt.splitlines():
            parts = line.split()
            if len(parts) == 2:
                res[parts[0]] = int(parts[1])
    return res


def parse_cgroup_stat(cg_dir):
    txt = read_text(Path(cg_dir) / "memory.stat") or ""
    result = {}
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                result[parts[0]] = int(parts[1])
            except ValueError:
                continue
    return result


def cgroup_failure_snapshot(parent_cg):
    snapshot = {}
    for session in Path(parent_cg).glob("bench-session-*"):
        snapshot[session.name] = {
            "memory.current": read_text(session / "memory.current"),
            "memory.peak": read_text(session / "memory.peak"),
            "memory.max": read_text(session / "memory.max"),
            "memory.swap.current": read_text(session / "memory.swap.current"),
            "memory.swap.peak": read_text(session / "memory.swap.peak"),
            "memory.events": read_text(session / "memory.events"),
            "memory.stat": read_text(session / "memory.stat"),
            "memory.pressure": read_text(session / "memory.pressure"),
            "cgroup.procs": read_text(session / "cgroup.procs"),
        }
    return snapshot


def parse_zram_mm_stats():
    swaps = read_text("/proc/swaps") or ""
    result = {}
    for line in swaps.splitlines()[1:]:
        device = line.split()[0]
        if not device.startswith("/dev/zram"):
            continue
        stats = read_text(Path("/sys/block") / Path(device).name / "mm_stat")
        if stats:
            try:
                result[device] = [int(value) for value in stats.split()]
            except ValueError:
                result[device] = None
    return result


def zram_environment():
    swaps = read_text("/proc/swaps") or ""
    devices = {}
    for line in swaps.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 5 or not fields[0].startswith("/dev/zram"):
            continue
        device = fields[0]
        sysfs = Path("/sys/block") / Path(device).name
        devices[device] = {
            "size_kib": int(fields[2]),
            "used_kib": int(fields[3]),
            "priority": int(fields[4]),
            "disksize_bytes": read_int(sysfs / "disksize"),
            "compression_algorithm": read_text(sysfs / "comp_algorithm"),
            "mm_stat": parse_zram_mm_stats().get(device),
        }
    return devices


def process_is_in_cgroup(pid, cg_dir):
    contents = read_text(f"/proc/{pid}/cgroup") or ""
    relative = next((line[3:] for line in contents.splitlines() if line.startswith("0::")), None)
    if relative is None:
        return False
    expected = str(Path(cg_dir).resolve().relative_to(Path("/sys/fs/cgroup").resolve()))
    return relative.lstrip("/") == expected


def terminate_process(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        proc.kill()
    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    ACTIVE_PROCESSES.discard(proc)


def communicate_bounded(proc, timeout, name):
    try:
        result = proc.communicate(timeout=timeout)
        ACTIVE_PROCESSES.discard(proc)
        return result
    except subprocess.TimeoutExpired as exc:
        terminate_process(proc)
        stdout = exc.output or b""
        stderr = exc.stderr or b""
        raise TimeoutError(
            f"{name} exceeded its {timeout}s bound; stdout={stdout[-1000:]!r}; stderr={stderr[-1000:]!r}"
        ) from exc


def wait_for_worker_ready(proc, timeout=60):
    if proc.stdout is None:
        raise RuntimeError("background worker stdout pipe is unavailable")
    selector = selectors.DefaultSelector()
    try:
        selector.register(proc.stdout, selectors.EVENT_READ)
        if not selector.select(timeout):
            terminate_process(proc)
            raise TimeoutError(f"background worker did not finish allocation within {timeout}s")
        line = proc.stdout.readline().strip()
        if line != b"READY":
            stdout, stderr = communicate_bounded(proc, 5, "background worker")
            raise RuntimeError(
                f"background worker exited before readiness; stdout={stdout[-1000:]!r}; stderr={stderr[-1000:]!r}"
            )
    finally:
        selector.close()


def wait_for_lease_ready(proc, timeout=30):
    if proc.stdout is None:
        raise RuntimeError("benchmark lease stdout pipe is unavailable")
    selector = selectors.DefaultSelector()
    try:
        selector.register(proc.stdout, selectors.EVENT_READ)
        if not selector.select(timeout):
            try:
                proc.stdin.write(b"DONE\n")
                proc.stdin.flush()
            except (AttributeError, OSError):
                pass
            terminate_process(proc)
            raise TimeoutError(f"benchmark lease did not become ready within {timeout}s")
        line = proc.stdout.readline().decode(errors="replace").strip()
        if line != "READY":
            stdout, stderr = communicate_bounded(proc, 5, "benchmark lease startup")
            raise RuntimeError(
                f"benchmark lease failed before readiness; stdout={stdout[-1000:]!r}; stderr={stderr[-1000:]!r}"
            )
    finally:
        selector.close()


def parse_proc_metrics(pid):
    status = read_text(f"/proc/{pid}/status") or ""
    rss_kib = 0
    hwm_kib = 0
    vol_ctx = 0
    nonvol_ctx = 0
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            rss_kib = int(line.split()[1])
        elif line.startswith("VmHWM:"):
            hwm_kib = int(line.split()[1])
        elif line.startswith("voluntary_ctxt_switches:"):
            vol_ctx = int(line.split()[1])
        elif line.startswith("nonvoluntary_ctxt_switches:"):
            nonvol_ctx = int(line.split()[1])
    pss_kib = None
    smaps = read_text(f"/proc/{pid}/smaps_rollup")
    if smaps:
        for line in smaps.splitlines():
            if line.startswith("Pss:"):
                pss_kib = int(line.split()[1])
                break
    try:
        fd_count = len(os.listdir(f"/proc/{pid}/fd"))
    except OSError:
        fd_count = None
    return {
        "rss_kib": rss_kib,
        "peak_rss_kib": hwm_kib,
        "pss_kib": pss_kib,
        "voluntary_ctxt_switches": vol_ctx,
        "nonvoluntary_ctxt_switches": nonvol_ctx,
        "fd_count": fd_count,
    }


def process_cpu_runtimes_ns(pid):
    task_root = Path(f"/proc/{pid}/task")
    try:
        task_paths = list(task_root.iterdir())
    except OSError:
        return None
    runtimes = {}
    if not task_paths:
        return None
    for task_path in task_paths:
        schedstat = read_text(task_path / "schedstat")
        fields = schedstat.split() if schedstat else []
        if not fields:
            return None
        try:
            # The first /proc/<pid>/task/<tid>/schedstat field is CPU runtime ns.
            runtime_ns = int(fields[0])
        except ValueError:
            return None
        if runtime_ns < 0:
            return None
        runtimes[int(task_path.name)] = runtime_ns
    return runtimes


def write_cg(cg_dir, file_name, value):
    Path(cg_dir, file_name).write_text(str(value))


def spawn_in_cgroup(cg_dir, cmd, env=None):
    expected = str(Path(cg_dir).resolve().relative_to(Path("/sys/fs/cgroup").resolve()))
    read_fd, write_fd = os.pipe()
    child_env = dict(os.environ if env is None else env)
    child_env["XYNOOS_CGROUP_TARGET"] = str(Path(cg_dir).resolve())
    child_env["XYNOOS_EXPECTED_CGROUP"] = expected
    wrapper = (
        "set -eu\n"
        "printf '%s\\n' \"$$\" > \"$XYNOOS_CGROUP_TARGET/cgroup.procs\"\n"
        "relative=''\n"
        "while IFS=: read -r hierarchy controllers path; do\n"
        "  if [[ \"$hierarchy\" == '0' ]]; then relative=\"${path#/}\"; break; fi\n"
        "done < /proc/self/cgroup\n"
        "[[ \"$relative\" == \"$XYNOOS_EXPECTED_CGROUP\" ]]\n"
        f"printf R >&{write_fd}\n"
        f"exec {write_fd}>&-\n"
        "exec \"$@\"\n"
    )
    try:
        proc = subprocess.Popen(
            ["bash", "-c", wrapper, "xynoos-cgroup-launch", *cmd],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=child_env,
            pass_fds=(write_fd,),
            start_new_session=True,
        )
    except Exception:
        os.close(read_fd)
        raise
    finally:
        os.close(write_fd)
    selector = selectors.DefaultSelector()
    try:
        selector.register(read_fd, selectors.EVENT_READ)
        if not selector.select(5):
            terminate_process(proc)
            raise TimeoutError(f"process did not join cgroup {cg_dir} within 5s")
        if os.read(read_fd, 1) != b"R":
            stdout, stderr = communicate_bounded(proc, 5, "cgroup process launch")
            raise RuntimeError(
                f"process failed to join cgroup {cg_dir}; stdout={stdout[-1000:]!r}; stderr={stderr[-1000:]!r}"
            )
    finally:
        selector.close()
        os.close(read_fd)
    if not process_is_in_cgroup(proc.pid, cg_dir):
        terminate_process(proc)
        raise RuntimeError(f"process PID {proc.pid} failed cgroup membership readback for {cg_dir}")
    ACTIVE_PROCESSES.add(proc)
    return proc


def summarize(values):
    if not values:
        return {"n": 0, "median": None, "mean": None, "stddev": None, "iqr": None, "ci95_half": None, "min": None, "max": None}
    s = sorted(values)
    n = len(s)
    med = statistics.median(s)
    mean = statistics.fmean(s)
    sd = statistics.stdev(s) if n > 1 else 0.0
    q1 = statistics.quantiles(s, n=4)[0] if n >= 4 else s[0]
    q3 = statistics.quantiles(s, n=4)[2] if n >= 4 else s[-1]
    ci95 = 2.776 * (sd / math.sqrt(n)) if n == 5 else (1.96 * sd / math.sqrt(n) if n > 1 else 0.0)
    return {
        "n": n,
        "median": round(med, 3),
        "mean": round(mean, 3),
        "stddev": round(sd, 3),
        "iqr": round(q3 - q1, 3),
        "ci95_half": round(ci95, 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
    }


def start_local_http_server():
    class QuietHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = BROWSER_HTML
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def write_compilation_corpus(path, function_count=2000):
    lines = ["#include <stdio.h>\n"]
    for fn in range(function_count):
        lines.append(
            f"__attribute__((noinline)) static int fn_{fn}(int x) "
            f"{{ return ((x * {fn + 3}) ^ {fn * 17}) + (x >> 2) + {fn % 97}; }}\n"
        )
    lines.append("static int (*functions[])(int) = {" + ",".join(f"fn_{fn}" for fn in range(function_count)) + "};\n")
    lines.append(
        "int main(void) { int acc = 0; for (int i = 0; i < 8; ++i) "
        "for (unsigned f = 0; f < sizeof(functions)/sizeof(functions[0]); ++f) "
        "acc += functions[f](i); printf(\"%d\\n\", acc); return 0; }\n"
    )
    Path(path).write_text("".join(lines), encoding="utf-8")
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def command_version(executable):
    if not executable:
        return None
    try:
        result = subprocess.run([executable, "--version"], capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = result.stdout or result.stderr
    return output.splitlines()[0] if output else None


def run_single_trial(
    parent_cg,
    xynoos_bin,
    candidate,
    profile_cfg,
    workload_kind,
    http_port,
    work_dir,
):
    session_cg = Path(parent_cg) / f"bench-session-{os.getpid()}-{int(time.time() * 1000)}"
    fg_cg = session_cg / "fg"
    bg_cg = session_cg / "bg"
    session_cg.mkdir(parents=True, exist_ok=True)
    # The trial is valid only when its requested cgroup controls are available
    # and read back. Never continue with an unconstrained approximation.
    avail_ctrl = set((read_text(Path(parent_cg) / "cgroup.controllers") or "").split())
    required_ctrl = {"memory", "cpu"}
    missing_ctrl = required_ctrl - avail_ctrl
    if missing_ctrl:
        raise RuntimeError(f"delegated cgroup is missing controllers: {sorted(missing_ctrl)}")
    write_cg(session_cg, "cgroup.subtree_control", "+memory +cpu")
    enabled_ctrl = set((read_text(session_cg / "cgroup.subtree_control") or "").split())
    if not required_ctrl.issubset(enabled_ctrl):
        raise RuntimeError(f"session controllers did not enable: requested={sorted(required_ctrl)} readback={sorted(enabled_ctrl)}")
    fg_cg.mkdir(exist_ok=True)
    bg_cg.mkdir(exist_ok=True)

    # Apply profile limits to session_cg (shared contention ceiling + CPU cap)
    write_cg(session_cg, "memory.max", str(profile_cfg["session_mem_bytes"]))
    memory_max_readback = read_text(session_cg / "memory.max")
    if memory_max_readback != str(profile_cfg["session_mem_bytes"]):
        raise RuntimeError(f"session memory.max mismatch: wanted={profile_cfg['session_mem_bytes']} readback={memory_max_readback}")
    write_cg(session_cg, "cpu.max", profile_cfg["cpu_max"])
    cpu_max_readback = read_text(session_cg / "cpu.max")
    if cpu_max_readback != profile_cfg["cpu_max"]:
        raise RuntimeError(f"session cpu.max mismatch: wanted={profile_cfg['cpu_max']} readback={cpu_max_readback}")
    if not (session_cg / "memory.pressure").is_file():
        raise RuntimeError(f"session cgroup PSI is unavailable: {session_cg / 'memory.pressure'}")

    daemon_proc = None
    daemon_out_fh = None
    lease_proc = None
    lease_control_before = None
    lease_mutation_readback_verified = False
    lease_restored = False
    daemon_pid_file = Path(work_dir) / "daemon.pid"
    daemon_out = Path(work_dir) / "daemon.json"
    daemon_metrics = {}
    daemon_cpu_start_ns = None
    daemon_cpu_start_time = None
    bench_bin = str(Path(xynoos_bin).with_name("xynoos-bench"))

    if candidate in ("candidate_c_observe_only", "candidate_d_advisory"):
        mode_flag = "observe-only" if candidate == "candidate_c_observe_only" else "advisory"
        daemon_out_fh = open(daemon_out, "w")
        daemon_proc = subprocess.Popen(
            [xynoos_bin, "daemon", "--mode", mode_flag, "--interval-ms", "200", "--pid-file", str(daemon_pid_file)],
            stdout=daemon_out_fh,
            stderr=daemon_out_fh,
        )
        ACTIVE_PROCESSES.add(daemon_proc)
        time.sleep(0.25)
        if daemon_proc.poll() is not None:
            daemon_out_fh.flush()
            raise RuntimeError(f"{mode_flag} daemon exited during startup: {read_text(daemon_out)}")
        daemon_cpu_start_ns = process_cpu_runtimes_ns(daemon_proc.pid)
        daemon_cpu_start_time = time.monotonic()
    elif candidate in ("candidate_e_transactional", "candidate_e_old_transactional"):
        # Historical aggressive static 55% session memory clamp
        target_fg_low = min(int(profile_cfg["session_mem_bytes"] * 0.45), 64 * 1024 * 1024)
        fg_low = target_fg_low // 4096 * 4096
        contended = profile_cfg["bg_alloc_mib"] * 1024 * 1024 >= int(profile_cfg["session_mem_bytes"] * 0.85)
        target_bg_high = min(int(profile_cfg["session_mem_bytes"] * 0.55), 512 * 1024 * 1024)
        bg_high = (target_bg_high // 4096 * 4096) if contended else 0
        lease_env = os.environ.copy()
        lease_env["XYNOOS_LEASE_JOURNAL_DIR"] = str(work_dir)
        lease_control_before = {
            "fg_memory_low": read_text(fg_cg / "memory.low"),
            "bg_memory_high": read_text(bg_cg / "memory.high"),
        }
        lease_proc = subprocess.Popen(
            [bench_bin, "workload-lease", str(fg_cg), str(fg_low), str(bg_cg), str(bg_high)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=lease_env,
        )
        ACTIVE_PROCESSES.add(lease_proc)
        wait_for_lease_ready(lease_proc, timeout=30)
        lease_mutation_readback_verified = (
            read_text(fg_cg / "memory.low") == str(fg_low)
            and read_text(bg_cg / "memory.high") == (str(bg_high) if bg_high > 0 else lease_control_before["bg_memory_high"])
        )
        if not lease_mutation_readback_verified:
            raise RuntimeError("benchmark lease kernel control readback did not match its requested values")
    elif candidate == "candidate_e_new_transactional":
        # Revised resource-aware transactional policy:
        # 1. Protect foreground memory.low (up to 40% session memory, bounded at 64 MiB)
        target_fg_low = min(int(profile_cfg["session_mem_bytes"] * 0.40), 64 * 1024 * 1024)
        fg_low = target_fg_low // 4096 * 4096
        # 2. Adaptive background memory.high: avoid starving background compilation / interactive work!
        contended = profile_cfg["bg_alloc_mib"] * 1024 * 1024 >= int(profile_cfg["session_mem_bytes"] * 0.85)
        if not contended:
            bg_high = 0
        elif workload_kind == "dev_compile":
            # For compilation, do not throttle below working set: grant at least 95% of background memory demand
            target_bg_high = min(int(profile_cfg["bg_alloc_mib"] * 1024 * 1024 * 0.95), 512 * 1024 * 1024)
            bg_high = target_bg_high // 4096 * 4096
        elif workload_kind == "browser_headless":
            # For browser, protect foreground while keeping background bounded progressively
            target_bg_high = min(max(int(profile_cfg["session_mem_bytes"] * 0.70), 96 * 1024 * 1024), 512 * 1024 * 1024)
            bg_high = target_bg_high // 4096 * 4096
        else:
            # Interactive / mixed: give background at least 75% headroom to prevent direct reclaim thrash
            target_bg_high = min(max(int(profile_cfg["session_mem_bytes"] * 0.75), 100 * 1024 * 1024), 512 * 1024 * 1024)
            bg_high = target_bg_high // 4096 * 4096
        lease_env = os.environ.copy()
        lease_env["XYNOOS_LEASE_JOURNAL_DIR"] = str(work_dir)
        lease_control_before = {
            "fg_memory_low": read_text(fg_cg / "memory.low"),
            "bg_memory_high": read_text(bg_cg / "memory.high"),
        }
        lease_proc = subprocess.Popen(
            [bench_bin, "workload-lease", str(fg_cg), str(fg_low), str(bg_cg), str(bg_high)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=lease_env,
        )
        ACTIVE_PROCESSES.add(lease_proc)
        wait_for_lease_ready(lease_proc, timeout=30)
        lease_mutation_readback_verified = (
            read_text(fg_cg / "memory.low") == str(fg_low)
            and read_text(bg_cg / "memory.high") == (str(bg_high) if bg_high > 0 else lease_control_before["bg_memory_high"])
        )
        if not lease_mutation_readback_verified:
            raise RuntimeError("benchmark lease kernel control readback did not match its requested values")

    vm_before = parse_vmstat()
    psi_mem_initial = parse_psi(session_cg / "memory.pressure")
    psi_cpu_initial = parse_psi(session_cg / "cpu.pressure")
    psi_io_initial = parse_psi(session_cg / "io.pressure")
    memory_events_before = parse_cgroup_events(session_cg)
    memory_stat_before = parse_cgroup_stat(session_cg)
    memory_swap_before = read_int(session_cg / "memory.swap.current")
    zram_stats_before = parse_zram_mm_stats()

    # Background worker allocates and re-touches real anonymous memory pages.
    bg_mb = profile_cfg["bg_alloc_mib"]
    bg_code = (
        "import time, os\n"
        f"chunks = []\n"
        f"for i in range({bg_mb}):\n"
        "    b = bytearray(1024 * 1024)\n"
        "    for k in range(0, len(b), 4096):\n"
        "        b[k] = (i + k) & 0xFF\n"
        "    chunks.append(b)\n"
        "    if i % 8 == 0:\n"
        "        time.sleep(0.01)\n"
        "print('READY', flush=True)\n"
        "for r in range(2):\n"
        "    for idx, b in enumerate(chunks):\n"
        "        for k in range(0, len(b), 4096):\n"
        "            b[k] = (b[k] + 1) & 0xFF\n"
        "        if idx % 32 == 0:\n"
        "            time.sleep(0.002)\n"
        "    print(f'PROGRESS:{r + 1}', flush=True)\n"
        "print('COMPLETE:' + str(sum(b[0] for b in chunks)), flush=True)\n"
    )
    bg_worker_input_sha256 = hashlib.sha256(bg_code.encode()).hexdigest()
    bg_setup_started = time.monotonic()
    bg_proc = spawn_in_cgroup(bg_cg, [sys.executable, "-c", bg_code])
    wait_for_worker_ready(bg_proc, timeout=60)
    bg_setup_wall_s = time.monotonic() - bg_setup_started
    psi_mem_before = parse_psi(session_cg / "memory.pressure")
    psi_cpu_before = parse_psi(session_cg / "cpu.pressure")
    psi_io_before = parse_psi(session_cg / "io.pressure")
    memory_current_ready = read_int(session_cg / "memory.current")
    memory_stat_ready = parse_cgroup_stat(session_cg)
    memory_swap_ready = read_int(session_cg / "memory.swap.current")
    t_wall_0 = time.monotonic()

    # Foreground workload inside fg_cg
    fg_latencies_ms = []
    fg_wall_s = 0.0
    fg_ok = True
    browser_ms = None
    browser_interaction_latencies_ms = []
    browser_dom_verified = None
    compiler_ok = None
    compiler_wall_s = 0.0
    compiler_input_sha256 = None
    compiler_output_sha256 = None
    browser_page_sha256 = hashlib.sha256(BROWSER_HTML).hexdigest()
    if workload_kind == "dev_compile":
        fg_ok = None

    if workload_kind in ("interactive_probe", "mixed_multitask"):
        # Interactive probe: 60 bounded HTTP/compute requests while background pressure runs
        probe_code = (
            "import time, urllib.request, json\n"
            f"url = 'http://127.0.0.1:{http_port}/'\n"
            "lats = []\n"
            "for i in range(60):\n"
            "    t0 = time.monotonic()\n"
            "    with urllib.request.urlopen(url, timeout=5) as resp:\n"
            "        _ = resp.read()\n"
            "    # small working-set allocation touch\n"
            "    buf = bytearray(262144)\n"
            "    buf[0] = i & 0xFF\n"
            "    buf[-1] = i & 0xFF\n"
            "    lats.append((time.monotonic() - t0) * 1000.0)\n"
            "    time.sleep(0.015)\n"
            "print(json.dumps(lats))\n"
        )
        t_fg0 = time.monotonic()
        fg_proc = spawn_in_cgroup(fg_cg, [sys.executable, "-c", probe_code])

        comp_proc = None
        t_compiler_0 = None
        if workload_kind == "mixed_multitask":
            c_src = Path(work_dir) / "sample.c"
            c_out = Path(work_dir) / "sample.bin"
            compiler_input_sha256 = write_compilation_corpus(c_src)
            compiler = shutil.which("gcc") or shutil.which("cc")
            if compiler:
                t_compiler_0 = time.monotonic()
                comp_proc = spawn_in_cgroup(bg_cg, [compiler, "-O2", str(c_src), "-o", str(c_out)])

        out, err = communicate_bounded(fg_proc, 60, f"foreground {workload_kind} probe")
        if fg_proc.returncode == 0:
            try:
                fg_latencies_ms = json.loads(out.decode().strip())
            except (UnicodeDecodeError, json.JSONDecodeError):
                fg_ok = False
            if len(fg_latencies_ms) != 60:
                fg_ok = False
        else:
            fg_ok = False
        fg_wall_s = time.monotonic() - t_fg0
        if comp_proc is not None:
            communicate_bounded(comp_proc, 60, "mixed-workload compiler")
            compiler_wall_s = time.monotonic() - t_compiler_0
            compiler_ok = comp_proc.returncode == 0 and c_out.is_file() and c_out.stat().st_size > 0
            if c_out.is_file():
                compiler_output_sha256 = hashlib.sha256(c_out.read_bytes()).hexdigest()

    elif workload_kind == "dev_compile":
        # The compiler is a background workload sharing bg_cg with the memory worker.
        c_src = Path(work_dir) / "compile_unit.c"
        c_out = Path(work_dir) / "compile_unit.bin"
        compiler_input_sha256 = write_compilation_corpus(c_src)
        compiler = shutil.which("gcc") or shutil.which("cc")
        if compiler:
            t_compiler_0 = time.monotonic()
            comp_proc = spawn_in_cgroup(bg_cg, [compiler, "-O2", str(c_src), "-o", str(c_out)])
            communicate_bounded(comp_proc, 90, "background compiler")
            compiler_wall_s = time.monotonic() - t_compiler_0
            compiler_ok = comp_proc.returncode == 0 and c_out.is_file() and c_out.stat().st_size > 0
            if c_out.is_file():
                compiler_output_sha256 = hashlib.sha256(c_out.read_bytes()).hexdigest()
        else:
            compiler_ok = False

    elif workload_kind == "browser_headless":
        browser = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
        if browser:
            t_fg0 = time.monotonic()
            for b_idx in range(3):
                b_profile = Path(work_dir) / f"chrome-prof-{b_idx}"
                b_profile.mkdir(parents=True, exist_ok=True)
                b0 = time.monotonic()
                bp = spawn_in_cgroup(
                    fg_cg,
                    [
                        browser,
                        "--headless",
                        "--no-sandbox",
                        "--disable-gpu",
                        f"--user-data-dir={b_profile}",
                        "--dump-dom",
                        f"http://127.0.0.1:{http_port}/",
                    ],
                )
                browser_out, _browser_err = communicate_bounded(bp, 45, "headless browser")
                interaction_match = re.search(rb"interaction_ms:([0-9]+(?:\.[0-9]+)?)", browser_out)
                if bp.returncode == 0 and BROWSER_EXPECTED_MARKER in browser_out and interaction_match:
                    fg_latencies_ms.append((time.monotonic() - b0) * 1000.0)
                    browser_interaction_latencies_ms.append(float(interaction_match.group(1)))
                    browser_dom_verified = True
                else:
                    fg_ok = False
                    browser_dom_verified = False
                shutil.rmtree(b_profile, ignore_errors=True)
            fg_wall_s = time.monotonic() - t_fg0
            browser_ms = statistics.median(fg_latencies_ms) if fg_latencies_ms else None
        else:
            fg_ok = False

    bg_out, bg_err = communicate_bounded(bg_proc, 90, "background memory worker")
    bg_output = bg_out.decode(errors="replace")
    bg_progress = [line for line in bg_output.splitlines() if line.startswith("PROGRESS:")]
    bg_complete = any(line.startswith("COMPLETE:") for line in bg_output.splitlines())
    bg_ok = bg_proc.returncode == 0 and bg_progress == ["PROGRESS:1", "PROGRESS:2"] and bg_complete
    total_wall_s = time.monotonic() - t_wall_0

    if daemon_proc is not None:
        if daemon_proc.poll() is None:
            daemon_metrics = parse_proc_metrics(daemon_proc.pid)
            daemon_cpu_end_ns = process_cpu_runtimes_ns(daemon_proc.pid)
            daemon_cpu_end_time = time.monotonic()
            if (
                daemon_cpu_start_ns is not None
                and daemon_cpu_end_ns is not None
                and daemon_cpu_start_time is not None
            ):
                daemon_cpu_time_ns = sum(
                    max(0, daemon_cpu_end_ns.get(tid, 0) - start_ns)
                    for tid, start_ns in daemon_cpu_start_ns.items()
                ) + sum(
                    runtime_ns
                    for tid, runtime_ns in daemon_cpu_end_ns.items()
                    if tid not in daemon_cpu_start_ns
                )
                daemon_cpu_seconds = daemon_cpu_time_ns / 1_000_000_000
                daemon_cpu_elapsed = daemon_cpu_end_time - daemon_cpu_start_time
                daemon_metrics["cpu_time_ns"] = daemon_cpu_time_ns
                daemon_metrics["cpu_seconds"] = daemon_cpu_seconds
                daemon_metrics["cpu_pct_one_logical_cpu"] = (
                    daemon_cpu_seconds / daemon_cpu_elapsed * 100.0
                    if daemon_cpu_elapsed > 0
                    else None
                )
            daemon_proc.send_signal(signal.SIGTERM)
            try:
                daemon_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon_proc.kill()
                daemon_proc.wait()
        ACTIVE_PROCESSES.discard(daemon_proc)
    if daemon_out_fh is not None:
        daemon_out_fh.close()

    if lease_proc is not None:
        try:
            lease_proc.stdin.write(b"DONE\n")
            lease_proc.stdin.flush()
        except OSError:
            pass
        lease_out, lease_err = communicate_bounded(lease_proc, 10, "benchmark lease release")
        lease_lines = lease_out.decode(errors="replace").strip().splitlines()
        if not lease_lines:
            raise RuntimeError(f"benchmark lease returned no release result: {lease_err.decode(errors='replace')[-1000:]}")
        try:
            lease_result = json.loads(lease_lines[-1])
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"benchmark lease release result was not valid JSON: {lease_lines[-1]!r}") from exc
        if lease_result.get("fg_outcome") != "Restored" or lease_result.get("bg_outcome") not in ("None", "Some(Restored)"):
            raise RuntimeError(f"benchmark lease release reported an unverified outcome: {lease_result}")
        lease_restored = (
            read_text(fg_cg / "memory.low") == lease_control_before["fg_memory_low"]
            and read_text(bg_cg / "memory.high") == lease_control_before["bg_memory_high"]
        )
        if not lease_restored:
            raise RuntimeError("benchmark lease did not restore the original memory.low/memory.high controls")

    fg_events = parse_cgroup_events(fg_cg)
    bg_events = parse_cgroup_events(bg_cg)
    fg_peak = int(read_text(fg_cg / "memory.peak") or 0)
    bg_peak = int(read_text(bg_cg / "memory.peak") or 0)

    vm_after = parse_vmstat()
    psi_mem_after = parse_psi(session_cg / "memory.pressure")
    psi_cpu_after = parse_psi(session_cg / "cpu.pressure")
    psi_io_after = parse_psi(session_cg / "io.pressure")
    memory_events_after = parse_cgroup_events(session_cg)
    memory_stat_after = parse_cgroup_stat(session_cg)
    memory_swap_after = read_int(session_cg / "memory.swap.current")
    memory_swap_peak = read_int(session_cg / "memory.swap.peak")
    zram_stats_after = parse_zram_mm_stats()
    session_memory_peak = read_int(session_cg / "memory.peak")
    session_memory_current = read_int(session_cg / "memory.current")
    session_memory_max = read_int(session_cg / "memory.max")
    session_cpu_max = read_text(session_cg / "cpu.max")
    session_swap_max = read_text(session_cg / "memory.swap.max")

    # Cleanup cgroups
    for cg in (fg_cg, bg_cg, session_cg):
        try:
            cg.rmdir()
        except OSError:
            pass

    lats_sorted = sorted(fg_latencies_ms)
    p50 = statistics.median(lats_sorted) if lats_sorted else None
    p95 = lats_sorted[min(len(lats_sorted) - 1, int(len(lats_sorted) * 0.95))] if len(lats_sorted) >= 20 else None
    p99 = lats_sorted[min(len(lats_sorted) - 1, int(len(lats_sorted) * 0.99))] if len(lats_sorted) >= 100 else None
    max_stall = lats_sorted[-1] if lats_sorted else None

    return {
        "candidate": candidate,
        "workload": workload_kind,
        "fg_ok": fg_ok,
        "bg_ok": bg_ok,
        "total_wall_ms": round(total_wall_s * 1000.0, 2),
        "fg_wall_ms": round(fg_wall_s * 1000.0, 2),
        "compiler_wall_ms": round(compiler_wall_s * 1000.0, 2),
        "bg_setup_wall_ms": round(bg_setup_wall_s * 1000.0, 2),
        "fg_p50_ms": round(p50, 3) if p50 is not None else None,
        "fg_p95_ms": round(p95, 3) if p95 is not None else None,
        "fg_p99_ms": round(p99, 3) if p99 is not None else None,
        "fg_max_stall_ms": round(max_stall, 3) if max_stall is not None else None,
        "browser_startup_plus_navigation_ms": round(browser_ms, 2) if browser_ms is not None else None,
        "browser_interaction_latency_ms": summarize(browser_interaction_latencies_ms),
        "browser_dom_verified": browser_dom_verified,
        "browser_page_input_sha256": browser_page_sha256,
        "compiler_ok": compiler_ok,
        "compiler_input_sha256": compiler_input_sha256,
        "compiler_output_sha256": compiler_output_sha256,
        "background_worker_input_sha256": bg_worker_input_sha256,
        "background_worker_progress": bg_progress,
        "background_worker_completion_verified": bg_complete,
        "fg_peak_kib": fg_peak // 1024,
        "bg_peak_kib": bg_peak // 1024,
        "bg_high_throttle_events": bg_events.get("high", 0),
        "fg_oom_events": fg_events.get("oom", 0) + fg_events.get("oom_kill", 0),
        "bg_oom_events": bg_events.get("oom", 0) + bg_events.get("oom_kill", 0),
        "cgroup_controls_readback_verified": True,
        "cgroup_process_membership_verified": True,
        "benchmark_lease_path_used": lease_proc is not None,
        "benchmark_lease_mutation_readback_verified": lease_mutation_readback_verified,
        "benchmark_lease_restored": lease_restored if lease_proc is not None else None,
        "lease_control_before": lease_control_before,
        "session_memory_max_bytes": session_memory_max,
        "session_cpu_max": session_cpu_max,
        "session_memory_peak_bytes": session_memory_peak,
        "session_memory_current_at_ready_bytes": memory_current_ready,
        "session_memory_current_bytes": session_memory_current,
        "session_memory_events_delta": counter_delta(memory_events_before, memory_events_after),
        "session_memory_stat_delta": counter_delta(memory_stat_before, memory_stat_after),
        "session_memory_stat_delta_after_ready": counter_delta(memory_stat_ready, memory_stat_after),
        "session_swap_max": session_swap_max,
        "session_swap_current_before_bytes": memory_swap_before,
        "session_swap_current_at_ready_bytes": memory_swap_ready,
        "session_swap_current_after_bytes": memory_swap_after,
        "session_swap_peak_bytes": memory_swap_peak,
        "pgmajfault_delta": max(0, vm_after.get("pgmajfault", 0) - vm_before.get("pgmajfault", 0)),
        "pswpin_delta": max(0, vm_after.get("pswpin", 0) - vm_before.get("pswpin", 0)),
        "pswpout_delta": max(0, vm_after.get("pswpout", 0) - vm_before.get("pswpout", 0)),
        "mem_psi_scope": "trial_cgroup_v2",
        "mem_psi_some_us_setup_delta": psi_delta(psi_mem_initial, psi_mem_before),
        "mem_psi_some_us_delta": psi_delta(psi_mem_before, psi_mem_after),
        "mem_psi_full_us_setup_delta": psi_delta(psi_mem_initial, psi_mem_before, "full"),
        "mem_psi_full_us_delta": psi_delta(psi_mem_before, psi_mem_after, "full"),
        "cpu_psi_some_us_setup_delta": psi_delta(psi_cpu_initial, psi_cpu_before),
        "io_psi_some_us_setup_delta": psi_delta(psi_io_initial, psi_io_before),
        "cpu_psi_some_us_delta": psi_delta(psi_cpu_before, psi_cpu_after),
        "io_psi_some_us_delta": psi_delta(psi_io_before, psi_io_after),
        "zram_mm_stat_before": zram_stats_before,
        "zram_mm_stat_after": zram_stats_after,
        "daemon_rss_kib": daemon_metrics.get("rss_kib"),
        "daemon_peak_rss_kib": daemon_metrics.get("peak_rss_kib"),
        "daemon_pss_kib": daemon_metrics.get("pss_kib"),
        "daemon_cpu_time_ns": daemon_metrics.get("cpu_time_ns"),
        "daemon_cpu_seconds": daemon_metrics.get("cpu_seconds"),
        "daemon_cpu_pct_one_logical_cpu": daemon_metrics.get("cpu_pct_one_logical_cpu"),
        "daemon_fds": daemon_metrics.get("fd_count"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cgroup-parent", required=True)
    parser.add_argument("--xynoos-bin", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument(
        "--profiles",
        default="profile_b_4cpu_384mib_workload_cgroup",
        help="comma-separated workload-cgroup profiles (default: the 384 MiB, four-CPU profile)",
    )
    parser.add_argument("--seed", type=int, default=20261125)
    args = parser.parse_args()

    if args.trials < 1:
        parser.error("--trials must be at least 1")
    selected_profiles = [profile.strip() for profile in args.profiles.split(",") if profile.strip()]

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    profiles = {
        "profile_a_2cpu_256mib_workload_cgroup": {
            "logical_limit_desc": "2 CPU quota and 256 MiB workload-cgroup memory.max; not a 2 GiB guest",
            "session_mem_bytes": 256 * 1024 * 1024,
            "cpu_max": "200000 100000",
            "bg_alloc_mib": 248,
        },
        "profile_b_4cpu_384mib_workload_cgroup": {
            "logical_limit_desc": "4 CPU quota and 384 MiB workload-cgroup memory.max; not a 4 GiB guest",
            "session_mem_bytes": 384 * 1024 * 1024,
            "cpu_max": "400000 100000",
            "bg_alloc_mib": 368,
        },
        "profile_c_4cpu_768mib_workload_cgroup": {
            "logical_limit_desc": "4 CPU quota and 768 MiB workload-cgroup memory.max; not an 8 GiB guest",
            "session_mem_bytes": 768 * 1024 * 1024,
            "cpu_max": "400000 100000",
            "bg_alloc_mib": 220,
        },
    }
    unknown_profiles = sorted(set(selected_profiles) - set(profiles))
    if not selected_profiles or unknown_profiles:
        parser.error(f"unknown or empty --profiles selection: {unknown_profiles or args.profiles!r}")
    compiler_executable = shutil.which("gcc") or shutil.which("cc")
    browser_executable = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    if not compiler_executable:
        raise RuntimeError("compiler workload unavailable: install gcc or provide cc")
    if not browser_executable:
        raise RuntimeError("browser workload unavailable: install Chromium or Chrome")
    profiles = {name: profiles[name] for name in selected_profiles}

    candidates = [
        "baseline_a_std_linux",
        "baseline_b_zram_or_swap",
        "candidate_c_observe_only",
        "candidate_d_advisory",
        "candidate_e_old_transactional",
        "candidate_e_new_transactional",
    ]
    workloads = ["interactive_probe", "dev_compile", "mixed_multitask", "browser_headless"]
    zram_start = zram_environment()
    if not zram_start:
        raise RuntimeError("no active zram swap device; refusing to qualify the conventional zram baseline")

    cgroup_root = Path("/sys/fs/cgroup").resolve()
    parent_cg = Path(args.cgroup_parent).resolve()
    try:
        relative_parent = parent_cg.relative_to(cgroup_root)
    except ValueError as exc:
        raise RuntimeError(f"cgroup target is outside the cgroup v2 mount: {parent_cg}") from exc
    if not relative_parent.parts:
        raise RuntimeError("refusing to use the cgroup v2 root as the workload parent")
    parent_controllers = set((read_text(parent_cg / "cgroup.controllers") or "").split())
    if not {"memory", "cpu"}.issubset(parent_controllers):
        raise RuntimeError(f"workload cgroup parent is missing required controllers: {sorted({ 'memory', 'cpu' } - parent_controllers)}")
    if not (parent_cg / "memory.pressure").is_file():
        raise RuntimeError("workload cgroup parent has no memory.pressure interface")
    xynoos_bin = Path(args.xynoos_bin).resolve()
    if not xynoos_bin.is_file() or not os.access(xynoos_bin, os.X_OK):
        raise RuntimeError(f"xynoos executable is unavailable: {xynoos_bin}")

    preflight = {
        "source_commit": os.environ.get("GITHUB_SHA"),
        "kernel": read_text("/proc/sys/kernel/osrelease"),
        "architecture": os.uname().machine,
        "logical_cpus": os.cpu_count(),
        "cgroup_v2_workload_parent": str(parent_cg),
        "cgroup_controllers": sorted(parent_controllers),
        "profiles": profiles,
        "trials_per_profile_workload": args.trials,
        "compiler": compiler_executable,
        "compiler_version": command_version(compiler_executable),
        "browser": browser_executable,
        "browser_version": command_version(browser_executable),
        "active_zram": zram_start,
        "complete_constrained_guest_established": False,
        "production_adaptive_runtime_qualified": False,
    }
    (out_dir / "lab_preflight.json").write_text(json.dumps(preflight, indent=2))

    rng = random.Random(args.seed)
    all_rows = []
    trial_records_path = out_dir / "trial_records.jsonl"
    trial_records_path.write_text("")
    current_trial = {}
    srv, http_port = start_local_http_server()
    try:
        with tempfile.TemporaryDirectory(prefix="xynoos-lab-") as tmp:
            for prof_name, prof_cfg in profiles.items():
                # Qualify the 384 MiB workload cgroup first. Other workload budgets
                # require a separate, evidence-based selection by the CI workflow.
                n_trials = min(3, args.trials) if prof_name == "profile_c_4cpu_768mib_workload_cgroup" else args.trials
                for wl in workloads:
                    if prof_name == "profile_c_4cpu_768mib_workload_cgroup" and wl != "interactive_probe":
                        continue
                    for trial in range(n_trials):
                        order = list(candidates)
                        rng.shuffle(order)
                        for cand in order:
                            current_trial = {
                                "profile": prof_name,
                                "workload": wl,
                                "trial": trial,
                                "candidate": cand,
                            }
                            row = run_single_trial(
                                args.cgroup_parent,
                                args.xynoos_bin,
                                cand,
                                prof_cfg,
                                wl,
                                http_port,
                                tmp,
                            )
                            row["profile"] = prof_name
                            row["trial"] = trial
                            row["production_path_used"] = False
                            all_rows.append(row)
                            with trial_records_path.open("a", encoding="utf-8") as records:
                                records.write(json.dumps(row, sort_keys=True) + "\n")
        srv.shutdown()
    except Exception as exc:
        srv.shutdown()
        cgroup_snapshot = cgroup_failure_snapshot(parent_cg)
        cleanup_errors = []
        for proc in list(ACTIVE_PROCESSES):
            try:
                terminate_process(proc)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"process {proc.pid}: {cleanup_exc}")
        for session in parent_cg.glob("bench-session-*"):
            kill_file = session / "cgroup.kill"
            if kill_file.exists():
                try:
                    kill_file.write_text("1")
                except OSError as cleanup_exc:
                    cleanup_errors.append(f"cgroup {session}: {cleanup_exc}")
        failure = {
            "status": "FAILED_OR_INCOMPLETE",
            "source_commit": os.environ.get("GITHUB_SHA"),
            "failed_trial": current_trial,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "partial_completed_trials": len(all_rows),
            "cgroup_snapshot": cgroup_snapshot,
            "active_zram_at_failure": zram_environment(),
            "cleanup_errors": cleanup_errors,
        }
        (out_dir / "lab_failure.json").write_text(json.dumps(failure, indent=2))
        raise

    # Write CSV
    csv_path = out_dir / "lab_trials.csv"
    if all_rows:
        with open(csv_path, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(all_rows[0].keys()))
            writer.writeheader()
            writer.writerows(all_rows)

    # Aggregate statistics
    summary = {}
    for prof_name in profiles:
        summary[prof_name] = {}
        for wl in workloads:
            sub = [r for r in all_rows if r["profile"] == prof_name and r["workload"] == wl]
            if not sub:
                continue
            summary[prof_name][wl] = {}
            for cand in candidates:
                c_rows = [r for r in sub if r["candidate"] == cand]
                if not c_rows:
                    continue
                fg_rows = [r for r in c_rows if r["fg_ok"] is not None]
                compiler_rows = [r for r in c_rows if r["compiler_ok"] is not None]
                summary[prof_name][wl][cand] = {
                    "trials": len(c_rows),
                    "fg_ok_rate": round(sum(1 for r in fg_rows if r["fg_ok"]) / len(fg_rows), 3) if fg_rows else None,
                    "bg_ok_rate": round(sum(1 for r in c_rows if r["bg_ok"]) / len(c_rows), 3),
                    "compiler_ok_rate": round(sum(1 for r in compiler_rows if r["compiler_ok"]) / len(compiler_rows), 3) if compiler_rows else None,
                    "total_wall_ms": summarize([r["total_wall_ms"] for r in c_rows]),
                    "fg_wall_ms": summarize([r["fg_wall_ms"] for r in c_rows]),
                    "compiler_wall_ms": summarize([r["compiler_wall_ms"] for r in compiler_rows]),
                    "fg_p50_ms": summarize([r["fg_p50_ms"] for r in c_rows if r["fg_p50_ms"] is not None]),
                    "fg_p95_ms": summarize([r["fg_p95_ms"] for r in c_rows if r["fg_p95_ms"] is not None]),
                    "fg_p99_ms": summarize([r["fg_p99_ms"] for r in c_rows if r["fg_p99_ms"] is not None]),
                    "fg_max_stall_ms": summarize([r["fg_max_stall_ms"] for r in c_rows if r["fg_max_stall_ms"] is not None]),
                    "browser_startup_plus_navigation_ms": summarize([r["browser_startup_plus_navigation_ms"] for r in c_rows if r["browser_startup_plus_navigation_ms"] is not None]),
                    "browser_interaction_latency_ms": summarize([r["browser_interaction_latency_ms"]["median"] for r in c_rows if r["browser_interaction_latency_ms"]["n"] > 0]),
                    "mem_psi_some_us": summarize([r["mem_psi_some_us_delta"] for r in c_rows if r["mem_psi_some_us_delta"] is not None]),
                    "mem_psi_full_us": summarize([r["mem_psi_full_us_delta"] for r in c_rows if r["mem_psi_full_us_delta"] is not None]),
                    "pgmajfault_delta": summarize([r["pgmajfault_delta"] for r in c_rows]),
                    "cgroup_pgmajfault_delta": summarize([r["session_memory_stat_delta"].get("pgmajfault", 0) for r in c_rows]),
                    "cgroup_pgscan_delta": summarize([r["session_memory_stat_delta"].get("pgscan", 0) for r in c_rows]),
                    "cgroup_pgsteal_delta": summarize([r["session_memory_stat_delta"].get("pgsteal", 0) for r in c_rows]),
                    "cgroup_high_events": summarize([r["session_memory_events_delta"].get("high", 0) for r in c_rows]),
                    "cgroup_oom_kill_events": summarize([r["session_memory_events_delta"].get("oom_kill", 0) for r in c_rows]),
                    "cgroup_swap_peak_bytes": summarize([r["session_swap_peak_bytes"] for r in c_rows if r["session_swap_peak_bytes"] is not None]),
                    "benchmark_lease_mutation_readback_rate": round(sum(1 for r in c_rows if r["benchmark_lease_mutation_readback_verified"]) / len(c_rows), 3),
                    "benchmark_lease_restoration_rate": summarize([1 if r["benchmark_lease_restored"] else 0 for r in c_rows if r["benchmark_lease_restored"] is not None]),
                    "bg_high_throttle_events": summarize([r["bg_high_throttle_events"] for r in c_rows]),
                    "bg_oom_events": summarize([r["bg_oom_events"] for r in c_rows]),
                    "daemon_rss_kib": summarize([r["daemon_rss_kib"] for r in c_rows if r["daemon_rss_kib"] is not None]),
                    "daemon_peak_rss_kib": summarize([r["daemon_peak_rss_kib"] for r in c_rows if r["daemon_peak_rss_kib"] is not None]),
                    "daemon_pss_kib": summarize([r["daemon_pss_kib"] for r in c_rows if r["daemon_pss_kib"] is not None]),
                    "daemon_cpu_time_ns": summarize([r["daemon_cpu_time_ns"] for r in c_rows if r["daemon_cpu_time_ns"] is not None]),
                    "daemon_cpu_seconds": summarize([r["daemon_cpu_seconds"] for r in c_rows if r["daemon_cpu_seconds"] is not None]),
                    "daemon_cpu_pct_one_logical_cpu": summarize([r["daemon_cpu_pct_one_logical_cpu"] for r in c_rows if r["daemon_cpu_pct_one_logical_cpu"] is not None]),
                }

    # Controlled pairwise comparisons: Candidate E (Old & New) vs Baseline B (Optimized Linux)
    comparisons = {}
    for prof_name in summary:
        comparisons[prof_name] = {}
        for wl in summary[prof_name]:
            cand_b = summary[prof_name][wl].get("baseline_b_zram_or_swap")
            cand_e_old = summary[prof_name][wl].get("candidate_e_old_transactional") or summary[prof_name][wl].get("candidate_e_transactional")
            cand_e_new = summary[prof_name][wl].get("candidate_e_new_transactional")
            cand_c = summary[prof_name][wl].get("candidate_c_observe_only")
            comp = {}
            if cand_b and cand_e_old:
                b_p50 = cand_b.get("fg_p50_ms", {}).get("median")
                e_p50 = cand_e_old.get("fg_p50_ms", {}).get("median")
                if b_p50 and e_p50:
                    comp["old_policy_fg_p50_delta_pct"] = round((e_p50 - b_p50) / b_p50 * 100.0, 2)
                b_bg = cand_b.get("total_wall_ms", {}).get("median")
                e_bg = cand_e_old.get("total_wall_ms", {}).get("median")
                if b_bg and e_bg:
                    comp["old_policy_total_wall_ms_delta_pct"] = round((e_bg - b_bg) / b_bg * 100.0, 2)
            if cand_b and cand_e_new:
                b_p50 = cand_b.get("fg_p50_ms", {}).get("median")
                e_p50 = cand_e_new.get("fg_p50_ms", {}).get("median")
                if b_p50 and e_p50:
                    comp["new_policy_fg_p50_delta_pct"] = round((e_p50 - b_p50) / b_p50 * 100.0, 2)
                b_p95 = cand_b.get("fg_p95_ms", {}).get("median")
                e_p95 = cand_e_new.get("fg_p95_ms", {}).get("median")
                if b_p95 and e_p95:
                    comp["new_policy_fg_p95_delta_pct"] = round((e_p95 - b_p95) / b_p95 * 100.0, 2)
                b_psi = cand_b.get("mem_psi_some_us", {}).get("median")
                e_psi = cand_e_new.get("mem_psi_some_us", {}).get("median")
                if b_psi is not None and e_psi is not None and b_psi > 0:
                    comp["new_policy_mem_psi_reduction_pct"] = round((b_psi - e_psi) / b_psi * 100.0, 2)
                b_bg = cand_b.get("total_wall_ms", {}).get("median")
                e_bg = cand_e_new.get("total_wall_ms", {}).get("median")
                if b_bg and e_bg:
                    comp["new_policy_total_wall_ms_delta_pct"] = round((e_bg - b_bg) / b_bg * 100.0, 2)
            if cand_b and cand_c:
                b_p50 = cand_b.get("fg_p50_ms", {}).get("median")
                c_p50 = cand_c.get("fg_p50_ms", {}).get("median")
                if b_p50 and c_p50:
                    comp["observe_only_overhead_p50_pct"] = round((c_p50 - b_p50) / b_p50 * 100.0, 2)
            comparisons[prof_name][wl] = comp

    zram_end = zram_environment()
    swaps_txt = read_text("/proc/swaps") or ""
    swap_active = len(swaps_txt.splitlines()) > 1
    zram_active = bool(zram_end)
    pressure_evidence = {
        "cgroup_memory_psi_some": any((row.get("mem_psi_some_us_setup_delta") or 0) + (row.get("mem_psi_some_us_delta") or 0) > 0 for row in all_rows),
        "cgroup_memory_psi_full": any((row.get("mem_psi_full_us_setup_delta") or 0) + (row.get("mem_psi_full_us_delta") or 0) > 0 for row in all_rows),
        "cgroup_high_events": any(row.get("session_memory_events_delta", {}).get("high", 0) > 0 for row in all_rows),
        "cgroup_swap_peak": any((row.get("session_swap_peak_bytes") or 0) > 0 for row in all_rows),
        "cgroup_reclaim": any(
            row.get("session_memory_stat_delta", {}).get("pgscan", 0) > 0
            or row.get("session_memory_stat_delta", {}).get("pgsteal", 0) > 0
            for row in all_rows
        ),
    }
    memory_pressure_observed = any(pressure_evidence.values())
    env_meta = {
        "kernel": read_text("/proc/sys/kernel/osrelease"),
        "arch": os.uname().machine,
        "logical_cpus": os.cpu_count(),
        "swaps": swaps_txt,
        "swap_active": swap_active,
        "zram_devices": zram_end,
        "zram_devices_before": zram_start,
        "zram_devices_after": zram_end,
        "zram_active": zram_active,
        "active_zram_state_observed": zram_active,
        "conventional_tuning_profile_qualified": False,
        "memory_pressure_observed": memory_pressure_observed,
        "memory_pressure_evidence": pressure_evidence,
        "seed": args.seed,
        "browser_available": bool(shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")),
        "laboratory_scope": "delegated_workload_cgroup_v2",
        "complete_constrained_guest_established": False,
        "production_adaptive_runtime_qualified": False,
        "benchmark_lease_is_not_production_runtime": True,
        "profiles": profiles,
    }
    report = {
        "environment": env_meta,
        "profiles": profiles,
        "summary": summary,
        "comparisons_vs_baseline_b": comparisons,
        "configuration_comparison_valid": False,
        "comparative_effectiveness_qualification": "INCONCLUSIVE_BENCHMARK_LEASE_AND_UNVERIFIED_A_B_STATES",
        "production_runtime_path_used": False,
        "production_adaptive_effectiveness": "NOT_QUALIFIED",
    }
    (out_dir / "lab_summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
