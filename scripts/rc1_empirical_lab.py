#!/usr/bin/env python3
"""RC-1.1 Empirical Real-Workload Benchmark Laboratory for XYNOOS HyperCore.

Executes genuine application binaries on Linux and records the current process cgroup:
- Headless Browser (Chromium / Chrome / Firefox) against local deterministic HTTP server.
- Native C Compiler (GCC / Clang) compiling a fixed 2,000-function source corpus.
- Real Memory Pressure Worker actively touching anonymous pages.
- Real Storage I/O Worker measuring write, sync, read throughput and latency.
- Production daemon startup and ledger inspection. This script does not claim its
  workloads were moved into the daemon's target cgroup or that an intervention was effective.

Outputs machine-readable JSON containing full BenchmarkProvenance and paired statistical metrics.
NEVER run heavy stress workloads on the physical developer workstation; executed in GitHub Actions.
"""
import argparse
import atexit
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import http.server


def read_text(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def parse_psi(path):
    txt = read_text(path)
    if not txt:
        return {}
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


def current_cgroup_path():
    cgroup = read_text("/proc/self/cgroup") or ""
    for line in cgroup.splitlines():
        if line.startswith("0::"):
            return Path("/sys/fs/cgroup") / line[3:].lstrip("/")
    return None


def current_memory_psi_path():
    """Return PSI for the benchmark process cgroup, with an explicit host fallback."""
    cgroup = current_cgroup_path()
    if cgroup is not None:
        candidate = cgroup / "memory.pressure"
        if candidate.is_file():
            return candidate, "current_process_cgroup_v2"
    return Path("/proc/pressure/memory"), "host_global_fallback"


def current_memory_limit_bytes():
    cgroup = current_cgroup_path()
    value = read_text(cgroup / "memory.max") if cgroup is not None else None
    if not value or value == "max":
        return None
    try:
        return int(value)
    except ValueError:
        return None


def current_memory_events():
    cgroup = current_cgroup_path()
    text = read_text(cgroup / "memory.events") if cgroup is not None else None
    if not text:
        return None
    events = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2:
            try:
                events[fields[0]] = int(fields[1])
            except ValueError:
                continue
    return events


def active_zram_profile():
    swaps = read_text("/proc/swaps") or ""
    active_devices = [
        line.split()[0] for line in swaps.splitlines()[1:]
        if line.split() and line.split()[0].startswith("/dev/zram")
    ]
    zram = Path("/sys/block/zram0")
    algorithm = read_text(zram / "comp_algorithm") if zram.exists() else None
    if algorithm:
        algorithm = next(
            (item[1:-1] for item in algorithm.split() if item.startswith("[") and item.endswith("]")),
            None,
        )
    try:
        disk_size = int(read_text(zram / "disksize") or "") if zram.exists() else None
    except ValueError:
        disk_size = None
    return {
        "active_swap_devices": active_devices,
        "active_zram_swap": bool(active_devices),
        "zram_disksize_bytes": disk_size,
        "zram_compression_algorithm": algorithm,
        "zram_mm_stat": read_text(zram / "mm_stat") if zram.exists() else None,
    }


def counter_delta(before, after, group, key):
    old = before.get(group, {}).get(key)
    new = after.get(group, {}).get(key)
    return max(0, new - old) if isinstance(old, (int, float)) and isinstance(new, (int, float)) else None


def vmstat_delta(before, after, key):
    old = before.get(key)
    new = after.get(key)
    return max(0, new - old) if isinstance(old, int) and isinstance(new, int) else None


def host_memory_bytes():
    text = read_text("/proc/meminfo") or ""
    for line in text.splitlines():
        if line.startswith("MemTotal:"):
            fields = line.split()
            try:
                return int(fields[1]) * 1024
            except (IndexError, ValueError):
                return None
    return None


_DAEMON_PROCESSES = []


def cleanup_daemons():
    for process in _DAEMON_PROCESSES:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


atexit.register(cleanup_daemons)


def required_executable(names, workload):
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError(f"Required real {workload} executable not found: {', '.join(names)}")


def compute_stats(samples):
    if not samples:
        return {"n": 0, "median": 0.0, "mean": 0.0, "stddev": 0.0, "p95": 0.0, "iqr": 0.0, "ci95_half": 0.0}
    s = sorted(samples)
    n = len(s)
    med = statistics.median(s)
    mean = statistics.fmean(s)
    sd = statistics.stdev(s) if n > 1 else 0.0
    q1 = statistics.quantiles(s, n=4)[0] if n >= 4 else s[0]
    q3 = statistics.quantiles(s, n=4)[2] if n >= 4 else s[-1]
    t_val = 2.776 if n == 5 else 1.96
    ci95 = t_val * (sd / math.sqrt(n)) if n > 1 else 0.0
    p95_idx = min(int(math.floor(n * 0.95)), n - 1)
    return {
        "n": n,
        "raw_samples": [round(x, 2) for x in samples],
        "median": round(med, 2),
        "mean": round(mean, 2),
        "stddev": round(sd, 2),
        "p95": round(s[p95_idx], 2),
        "iqr": round(q3 - q1, 2),
        "ci95_half": round(ci95, 2),
        "min": round(s[0], 2),
        "max": round(s[-1], 2),
    }


def start_local_http_server():
    class QuietHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            html = (
                b"<!doctype html><html><head><title>XYNOOS Bench</title></head><body>"
                b"<div id='res'>Computing...</div><script>"
                b"let a = 0; for(let i=0; i<150000; i++) { a = (a + (i * 19) ^ (i >> 2)) % 1000000007; }"
                b"document.getElementById('res').textContent = 'DONE_ACC_' + a;"
                b"</script></body></html>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, fmt, *args):
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, srv.server_address[1]


def run_workload_trial(cfg_id, trial_idx, http_port, work_dir):
    trial_dir = Path(work_dir) / f"trial_{cfg_id}_{trial_idx}"
    trial_dir.mkdir(parents=True, exist_ok=True)

    psi_mem_path, psi_scope = current_memory_psi_path()
    psi_mem_0 = parse_psi(psi_mem_path)
    psi_io_0 = parse_psi("/proc/pressure/io")
    vmstat_0 = parse_vmstat()
    memory_events_0 = current_memory_events()
    zram_before = active_zram_profile()
    benchmark_cgroup = current_cgroup_path()
    benchmark_memory_limit = current_memory_limit_bytes()

    # 1. Real Browser Workload
    browser = required_executable(
        ["chromium", "google-chrome", "chromium-browser"], "browser"
    )
    prof_dir = trial_dir / "chrome_prof"
    prof_dir.mkdir(exist_ok=True)
    t_b0 = time.monotonic()
    p = subprocess.run(
        [
            browser,
            "--headless",
            "--no-sandbox",
            "--disable-gpu",
            f"--user-data-dir={prof_dir}",
            "--dump-dom",
            f"http://127.0.0.1:{http_port}/",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    browser_ms = (time.monotonic() - t_b0) * 1000.0
    shutil.rmtree(prof_dir, ignore_errors=True)
    if p.returncode != 0 or b"DONE_ACC_" not in p.stdout:
        raise RuntimeError(
            f"Real browser failed or did not complete the JavaScript workload: {p.returncode}"
        )

    # 2. Real Compiler Workload (GCC compiling deterministic C corpus)
    compiler = required_executable(["gcc", "clang", "cc"], "native C compiler")
    c_src = trial_dir / "corpus.c"
    c_bin = trial_dir / "corpus.bin"
    lines = ["#include <stdio.h>\n#include <stdint.h>\n"]
    for fn in range(2000):
        lines.append(f"__attribute__((noinline)) static uint64_t f_{fn}(uint64_t x) {{ return ((x * {fn + 13}) ^ {fn}) + (x >> 2) + {(fn * 31) % 1009}; }}\n")
    lines.append("int main(void) { uint64_t s=0; for(uint64_t i=0; i<10000; i++) s += f_0(i) + f_999(i) + f_1999(i); printf(\"RES=%lu\\n\", s); return 0; }\n")
    c_src.write_text("".join(lines))
    corpus_sha256 = hashlib.sha256(c_src.read_bytes()).hexdigest()

    t_c0 = time.monotonic()
    compile_result = subprocess.run([compiler, "-O2", str(c_src), "-o", str(c_bin)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45)
    compiler_ms = (time.monotonic() - t_c0) * 1000.0
    if compile_result.returncode != 0:
        raise RuntimeError(f"Native compiler failed: {compile_result.returncode}")
    run_p = subprocess.run([str(c_bin)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
    if run_p.returncode != 0 or b"RES=" not in run_p.stdout:
        raise RuntimeError("Compiled workload failed output-integrity validation")
    c_src.unlink(missing_ok=True)
    c_bin.unlink(missing_ok=True)

    # 3. Real Memory Pressure Workload (touch 512 MiB anonymous memory)
    mem_code = (
        "import time\n"
        "chunks = [bytearray(1024*1024) for _ in range(512)]\n"
        "for c in chunks:\n"
        "    for k in range(0, len(c), 4096):\n"
        "        c[k] = (k & 0xFF)\n"
        "for _ in range(3):\n"
        "    for c in chunks:\n"
        "        c[0] = (c[0] + 1) & 0xFF\n"
    )
    t_m0 = time.monotonic()
    p_mem = subprocess.run([sys.executable, "-c", mem_code], timeout=45)
    if p_mem.returncode != 0:
        raise RuntimeError(f"Memory workload failed: {p_mem.returncode}")
    mem_pressure_ms = (time.monotonic() - t_m0) * 1000.0

    # 4. Real Storage I/O Workload (32 MiB sequential block sync)
    test_io = trial_dir / "io_test.dat"
    t_io0 = time.monotonic()
    block = b"\x5A" * 65536
    with open(test_io, "wb") as f:
        for _ in range(512):
            f.write(block)
        f.flush()
        os.fsync(f.fileno())
    with open(test_io, "rb") as f:
        while f.read(65536):
            pass
    io_wall_s = max(time.monotonic() - t_io0, 0.001)
    io_throughput_mb_s = 64.0 / io_wall_s
    test_io.unlink(missing_ok=True)

    # Read deltas (check cgroup memory.pressure first if available)
    psi_mem_1 = parse_psi(psi_mem_path)
    psi_io_1 = parse_psi("/proc/pressure/io")
    vmstat_1 = parse_vmstat()

    memory_events_1 = current_memory_events()
    zram_after = active_zram_profile()
    mem_stall_us = counter_delta(psi_mem_0, psi_mem_1, "some", "total")
    mem_full_stall_us = counter_delta(psi_mem_0, psi_mem_1, "full", "total")
    io_stall_us = counter_delta(psi_io_0, psi_io_1, "some", "total")
    maj_faults = vmstat_delta(vmstat_0, vmstat_1, "pgmajfault")
    oom_events = None
    if memory_events_0 is not None and memory_events_1 is not None:
        if "oom" in memory_events_0 and "oom" in memory_events_1:
            oom_events = max(0, memory_events_1["oom"] - memory_events_0["oom"])

    shutil.rmtree(trial_dir, ignore_errors=True)

    return {
        "browser_nav_ms": browser_ms,
        "compiler_ms": compiler_ms,
        "browser_executable": browser,
        "compiler_executable": compiler,
        "compiler_corpus_sha256": corpus_sha256,
        "memory_pressure_ms": mem_pressure_ms,
        "memory_psi_scope": psi_scope,
        "benchmark_process_cgroup": str(benchmark_cgroup) if benchmark_cgroup else None,
        "memory_limit_bytes": benchmark_memory_limit,
        "storage_io_throughput_mb_s": io_throughput_mb_s,
        "mem_psi_stall_us": mem_stall_us,
        "mem_psi_full_stall_us": mem_full_stall_us,
        "io_psi_stall_us": io_stall_us,
        "major_page_faults": maj_faults,
        "swap_in_pages": vmstat_delta(vmstat_0, vmstat_1, "pswpin"),
        "swap_out_pages": vmstat_delta(vmstat_0, vmstat_1, "pswpout"),
        "cgroup_oom_events": oom_events,
        "zram_before": zram_before,
        "zram_after": zram_after,
        "concurrent_contention_tested": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials", type=int, default=5, help="Paired trials per configuration")
    parser.add_argument("--out-dir", type=Path, default=Path("rc1-qualification-results"), help="Output directory")
    parser.add_argument("--xynoos-bin", type=Path, default=Path("target/release/xynoos"), help="HyperCore CLI binary")
    args = parser.parse_args()

    if args.trials < 5:
        raise SystemExit("At least five repetitions are required for this qualification harness")
    if not args.xynoos_bin.is_file():
        raise SystemExit(f"Production CLI binary is required but missing: {args.xynoos_bin}")
    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir = args.out_dir.resolve()

    srv, http_port = start_local_http_server()
    atexit.register(srv.shutdown)

    configs = [
        ("A", "Host state as found; fresh native defaults not provisioned"),
        ("B", "Host state as found; conventional tuning not independently provisioned"),
        ("C", "ObserveOnly daemon started; host workload state otherwise unchanged"),
        ("D", "Advisory daemon started; host workload state otherwise unchanged"),
        ("E", "Static setup not executed; no distinct state established"),
        ("F", "Transactional daemon started without a scoped authorization grant"),
    ]

    results = []
    all_trials = []

    for cfg_id, cfg_name in configs:
        b_lats = []
        c_times = []
        m_times = []
        io_tps = []
        mem_psi = []
        mem_psi_full = []
        io_psi = []
        maj_flts = []
        swap_in = []
        swap_out = []
        oom_events = []
        trials = []

        daemon_proc = None
        ledger_file = args.out_dir / f"ledger_{cfg_id}.json"

        if cfg_id in ("C", "D", "F"):
            mode = "observe-only" if cfg_id == "C" else ("advisory" if cfg_id == "D" else "transactional")
            pid_file = args.out_dir / f"daemon_{cfg_id}.pid"
            daemon_cmd = [
                str(args.xynoos_bin), "daemon", "--mode", mode, "--interval-ms", "200",
                "--pid-file", str(pid_file), "--journal-file", str(args.out_dir / f"journal_{cfg_id}.json"),
                "--active-interventions-file", str(ledger_file),
            ]
            if cfg_id == "F":
                # An absent auth file resolves to the revoked, fail-closed default.
                daemon_cmd.extend(["--auth-file", str(args.out_dir / f"missing_auth_{cfg_id}.json")])

            daemon_proc = subprocess.Popen(
                daemon_cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            _DAEMON_PROCESSES.append(daemon_proc)
            time.sleep(0.3)
            if daemon_proc.poll() is not None:
                raise RuntimeError(
                    f"Production daemon failed to start in config {cfg_id}: {daemon_proc.returncode}"
                )

        for t in range(args.trials):
            m = run_workload_trial(cfg_id, t, http_port, args.out_dir)
            trials.append(m)
            b_lats.append(m["browser_nav_ms"])
            c_times.append(m["compiler_ms"])
            m_times.append(m["memory_pressure_ms"])
            io_tps.append(m["storage_io_throughput_mb_s"])
            for values, key in (
                (mem_psi, "mem_psi_stall_us"),
                (mem_psi_full, "mem_psi_full_stall_us"),
                (io_psi, "io_psi_stall_us"),
                (maj_flts, "major_page_faults"),
                (swap_in, "swap_in_pages"),
                (swap_out, "swap_out_pages"),
                (oom_events, "cgroup_oom_events"),
            ):
                if m[key] is not None:
                    values.append(m[key])

        daemon_rss_sample_kib = None
        if daemon_proc is not None and daemon_proc.poll() is None:
            try:
                status_txt = Path(f"/proc/{daemon_proc.pid}/status").read_text()
                for line in status_txt.splitlines():
                    if line.startswith("VmRSS:"):
                        daemon_rss_sample_kib = int(line.split()[1])
            except OSError:
                pass

        durable_lease_records_at_shutdown = None
        if ledger_file.exists():
            try:
                led_data = json.loads(ledger_file.read_text())
                durable_lease_records_at_shutdown = len(led_data.get("records", []))
            except Exception:
                durable_lease_records_at_shutdown = "unreadable"

        if daemon_proc is not None:
            daemon_proc.send_signal(signal.SIGTERM)
            try:
                daemon_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                daemon_proc.kill()
                daemon_proc.wait()

        all_trials.extend(trials)
        results.append({
            "config_id": cfg_id,
            "config_name": cfg_name,
            "configuration_state_verified": False,
            "configuration_comparison_valid": False,
            "browser_navigation_latency_ms": compute_stats(b_lats),
            "compiler_wall_duration_ms": compute_stats(c_times),
            "memory_workload_duration_ms": compute_stats(m_times),
            "storage_io_throughput_mb_s": compute_stats(io_tps),
            "memory_psi_stall_us": compute_stats(mem_psi),
            "memory_psi_full_stall_us": compute_stats(mem_psi_full),
            "io_psi_stall_us": compute_stats(io_psi),
            "major_page_faults": compute_stats(maj_flts),
            "swap_in_pages": compute_stats(swap_in),
            "swap_out_pages": compute_stats(swap_out),
            "cgroup_oom_events": compute_stats(oom_events) if oom_events else None,
            "daemon_rss_single_sample_kib": daemon_rss_sample_kib,
            "daemon_cpu_measurement": None,
            "durable_lease_records_at_shutdown": durable_lease_records_at_shutdown,
            "kernel_intervention_readback_verified": False,
            "concurrent_contention_tested": False,
            "trials": trials,
        })

    host_kernel = read_text("/proc/sys/kernel/osrelease") or "unknown"
    zram_profile = active_zram_profile()
    memory_limit = current_memory_limit_bytes()
    host_memory = host_memory_bytes()
    pressure_observed = any(
        trial["memory_psi_scope"] == "current_process_cgroup_v2"
        and (trial["mem_psi_stall_us"] or 0) + (trial["mem_psi_full_stall_us"] or 0) > 0
        for trial in all_trials
    )
    system_swap_out_observed = any((trial["swap_out_pages"] or 0) > 0 for trial in all_trials)
    constrained_memory = memory_limit is not None and host_memory is not None and memory_limit < host_memory
    source_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], check=True, stdout=subprocess.PIPE, text=True
    ).stdout.strip()
    browser_paths = sorted({trial["browser_executable"] for trial in all_trials})
    compiler_paths = sorted({trial["compiler_executable"] for trial in all_trials})
    corpus_hashes = sorted({trial["compiler_corpus_sha256"] for trial in all_trials})
    report_data = {
        "suite_name": "XYNOOS HyperCore Preview.4 Empirical Workload Benchmark Laboratory",
        "provenance": {
            "benchmark_type": "empirical_workload",
            "is_simulated": False,
            "actual_workload_executable": {"browser": browser_paths, "compiler": compiler_paths},
            "workload_source_identity": {"compiler_corpus_sha256": corpus_hashes},
            "runtime_source_commit": source_commit,
            "runtime_mode": "observational_runs_with_unverified_configuration_states",
            "environment": f"Linux {host_kernel}",
            "measurement_method": "monotonic_clock_with_available_cgroup_psi_vmstat_and_memory_events",
            "trial_count": args.trials,
            "memory_pressure_signal_observed": pressure_observed,
            "system_swap_out_observed": system_swap_out_observed,
            "memory_pressure_signal_limitations": "Current-process-cgroup PSI identifies pressure stalls for this cgroup. Swap-in/out counters are system-wide and cannot be attributed to this workload.",
            "active_zram_profile": zram_profile,
            "benchmark_process_cgroup": str(current_cgroup_path()) if current_cgroup_path() else None,
            "memory_limit_bytes": memory_limit,
            "host_memory_bytes": host_memory,
            "constrained_memory_limit_verified": constrained_memory,
            "kernel_mutation_occurred": None,
            "verified_kernel_intervention_count": None,
            "configuration_comparison_valid": False,
            "integrity_notice": "Real browser/compiler and memory/storage workloads ran sequentially. This harness does not provision distinct A–F states, isolate concurrent workload groups, verify a bounded memory guest, or read back adaptive kernel mutations.",
        },
        "configurations": results,
        "empirical_findings": [
            "A real browser, compiler, touched anonymous-memory worker, and fsync workload executed sequentially.",
            f"Active zram swap verified at report time: {zram_profile['active_zram_swap']}; this does not establish that zram handled the benchmark's swap activity.",
            f"Current-process-cgroup memory PSI stalls observed: {pressure_observed}; system-wide swap-out observed: {system_swap_out_observed}.",
            "A–F states are not independently provisioned; timing differences cannot be attributed to HyperCore configuration.",
            "This run did not verify an authorized kernel intervention, its effectiveness, or restoration.",
        ],
        "adaptive_effectiveness_status": "INCONCLUSIVE_NO_AUTHORIZED_PRODUCTION_INTERVENTION_OR_RESTORATION_READBACK",
        "overall_acceptance_verdict": "INCONCLUSIVE_CONFIGURATION_STATES_AND_ADAPTIVE_EFFECTIVENESS_NOT_QUALIFIED",
    }

    out_json = args.out_dir / "empirical-benchmark-results.json"
    out_json.write_text(json.dumps(report_data, indent=2))
    print(f"Empirical benchmark laboratory results saved to: {out_json}")


if __name__ == "__main__":
    main()
