#!/usr/bin/env python3
"""Exercise the continuous-adaptive CLI and daemon against a disposable cgroup.

This hosted-CI-only lab starts real Chromium, GCC, and a resident memory worker in
delegated child cgroups, grants the exact disposable target, and runs the actual
`xynoos daemon --mode continuous-adaptive` process. It records kernel telemetry,
durable intent/ledger readback, authorization revocation, and restoration. A run
without a policy action remains inconclusive; pressure or a recommendation alone
is never reported as an applied intervention or effectiveness result.

NEVER run this script on a developer workstation or outside a disposable runner.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

import benchmark_lab as lab


MiB = 1024 * 1024


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def parse_cgroup_memory_stat(path):
    result = {}
    for line in (lab.read_text(Path(path) / "memory.stat") or "").splitlines():
        fields = line.split()
        if len(fields) == 2:
            try:
                result[fields[0]] = int(fields[1])
            except ValueError:
                continue
    return result


def parse_swaps():
    result = []
    for line in (lab.read_text("/proc/swaps") or "").splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 5:
            try:
                result.append({
                    "filename": fields[0],
                    "size_kib": int(fields[2]),
                    "used_kib": int(fields[3]),
                    "priority": int(fields[4]),
                })
            except ValueError:
                continue
    return result


def parse_zram_devices():
    result = {}
    for device, values in lab.zram_environment().items():
        result[device] = values
    return result


def psi_totals(path):
    parsed = lab.parse_psi(path)
    if not parsed:
        return None
    return {
        kind: {"total_us": fields.get("total"), "avg10_pct": fields.get("avg10")}
        for kind, fields in parsed.items()
    }


def stats_snapshot(target):
    return {
        "sampled_at_monotonic_s": time.monotonic(),
        "memory_current_bytes": lab.read_int(target / "memory.current"),
        "memory_peak_bytes": lab.read_int(target / "memory.peak"),
        "memory_max": lab.read_text(target / "memory.max"),
        "memory_high": lab.read_text(target / "memory.high"),
        "memory_low": lab.read_text(target / "memory.low"),
        "memory_swap_current_bytes": lab.read_int(target / "memory.swap.current"),
        "memory_swap_peak_bytes": lab.read_int(target / "memory.swap.peak"),
        "memory_events": lab.parse_cgroup_events(target),
        "memory_stat": parse_cgroup_memory_stat(target),
        "memory_pressure": psi_totals(target / "memory.pressure"),
        "vmstat": lab.parse_vmstat(),
        "swaps": parse_swaps(),
        "zram": parse_zram_devices(),
    }


def deltas(before, after, keys):
    result = {}
    for key in keys:
        old = before.get(key)
        new = after.get(key)
        if isinstance(old, int) and isinstance(new, int):
            result[key] = max(0, new - old)
    return result


def cli_json(binary, args, timeout=15):
    result = subprocess.run(
        [binary, *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    payload = None
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        pass
    return {
        "returncode": result.returncode,
        "stdout": result.stdout[-4000:],
        "stderr": result.stderr[-4000:],
        "json": payload,
    }


def write_cgroup(path, name, value):
    (path / name).write_text(str(value), encoding="ascii")


def setup_target(parent, run_key, memory_mib):
    required = {"memory", "cpu"}
    controllers = set((lab.read_text(parent / "cgroup.controllers") or "").split())
    if not required.issubset(controllers):
        raise RuntimeError(f"delegated parent controllers missing: {sorted(required - controllers)}")

    target = parent / f"adaptive-e2e-{run_key}"
    if target.exists():
        raise RuntimeError(f"refusing to reuse existing disposable cgroup {target}")
    target.mkdir()
    try:
        write_cgroup(target, "cgroup.subtree_control", "+memory +cpu")
        enabled = set((lab.read_text(target / "cgroup.subtree_control") or "").split())
        if not required.issubset(enabled):
            raise RuntimeError(f"target failed to enable delegated controllers: {sorted(enabled)}")

        fg = target / "foreground"
        bg = target / "background"
        fg.mkdir()
        bg.mkdir()
        limit = memory_mib * MiB
        write_cgroup(target, "memory.max", limit)
        write_cgroup(target, "memory.swap.max", 512 * MiB)
        write_cgroup(target, "cpu.max", "400000 100000")
        controls = {
            "memory.max": str(limit),
            "memory.swap.max": str(512 * MiB),
            "cpu.max": "400000 100000",
        }
        for name, expected in controls.items():
            actual = lab.read_text(target / name)
            if actual != expected:
                raise RuntimeError(f"cgroup readback mismatch for {name}: expected={expected} actual={actual}")
        if not (target / "memory.pressure").is_file():
            raise RuntimeError("target cgroup PSI is unavailable")
        if not (target / "memory.swap.current").is_file():
            raise RuntimeError("target cgroup swap accounting is unavailable")
        return target, fg, bg, controls
    except Exception:
        cleanup_cgroup(target)
        raise


def worker_source(memory_mib):
    return f'''import signal, time
chunks = []
for index in range({memory_mib}):
    block = bytearray(1024 * 1024)
    for offset in range(0, len(block), 4096):
        block[offset] = (index + offset) & 0xff
    chunks.append(block)
    if index % 16 == 0:
        time.sleep(0.005)
print("READY", flush=True)
running = True
def stop(_signum, _frame):
    global running
    running = False
signal.signal(signal.SIGTERM, stop)
cycles = 0
while running:
    checksum = 0
    for index, block in enumerate(chunks):
        for offset in range(0, len(block), 4096):
            block[offset] = (block[offset] + 1) & 0xff
            checksum += block[offset]
        if index % 32 == 0:
            time.sleep(0.001)
    cycles += 1
    print(f"PROGRESS:{{cycles}}:{{checksum}}:{{time.monotonic()}}", flush=True)
    time.sleep(0.08)
print(f"STOPPED:{{cycles}}", flush=True)
'''


def browser_loop_source():
    return r'''import hashlib, json, os, shutil, subprocess, sys, tempfile, time
browser, url, profile_root, output, iterations, deadline = sys.argv[1:]
iterations = int(iterations)
deadline = float(deadline)
rows = []
started = time.monotonic()
expected = b"ok:399979;tasks:60;interaction_ms:"
for index in range(iterations):
    if time.monotonic() - started >= deadline:
        break
    profile = tempfile.mkdtemp(prefix="profile-", dir=profile_root)
    t0 = time.monotonic()
    try:
        result = subprocess.run(
            [browser, "--headless", "--no-sandbox", "--disable-gpu",
             "--disable-dev-shm-usage", "--disable-extensions",
             "--disable-background-networking", "--disable-default-apps",
             "--no-first-run", "--no-default-browser-check",
             "--disable-renderer-backgrounding", f"--user-data-dir={profile}",
             "--dump-dom", url],
            capture_output=True, timeout=20, check=False,
        )
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        marker = expected in result.stdout
        interaction = None
        token = b"interaction_ms:"
        pos = result.stdout.find(token)
        if pos >= 0:
            raw = result.stdout[pos + len(token):].split(b"<", 1)[0].split(b";", 1)[0]
            try:
                interaction = float(raw)
            except ValueError:
                interaction = None
        row = {
            "iteration": index,
            "status": "ok" if result.returncode == 0 and marker and interaction is not None else "failed",
            "returncode": result.returncode,
            "elapsed_ms": round(elapsed_ms, 3),
            "interaction_ms": interaction,
            "dom_marker_verified": marker,
            "dom_sha256": hashlib.sha256(result.stdout).hexdigest(),
            "completed_monotonic_s": time.monotonic(),
            "stderr_tail": result.stderr[-500:].decode(errors="replace"),
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        row = {"iteration": index, "status": "failed", "error": str(exc), "completed_monotonic_s": time.monotonic()}
    rows.append(row)
    with open(output, "w", encoding="utf-8") as handle:
        json.dump({"rows": rows}, handle, indent=2)
    shutil.rmtree(profile, ignore_errors=True)
print(json.dumps({"rows": rows}, sort_keys=True), flush=True)
'''


def wait_for_worker(proc, timeout=75):
    if proc.stdout is None:
        raise RuntimeError("background worker stdout is not captured")
    import selectors
    selector = selectors.DefaultSelector()
    try:
        selector.register(proc.stdout, selectors.EVENT_READ)
        if not selector.select(timeout):
            raise TimeoutError("memory worker did not reach its touched-page readiness barrier")
        line = proc.stdout.readline().decode(errors="replace").strip()
        if line != "READY":
            raise RuntimeError(f"unexpected memory worker readiness output: {line!r}")
    finally:
        selector.close()


def ledger_matches(path, target_relative, changed_controls, target_inode):
    ledger = read_json(path)
    if not ledger or not isinstance(ledger.get("records"), list):
        return False, ledger
    matching = [
        record for record in ledger["records"]
        if record.get("target_id") == target_relative
        and record.get("cgroup_inode") == target_inode
        and record.get("control") in changed_controls
        and record.get("status") == "applied"
    ]
    return bool(matching), matching


def monitor_and_revoke(binary, target, original, target_relative, target_stat, state_dir, daemon_state, daemon, args):
    deadline = time.monotonic() + args.runtime_deadline_seconds
    observed = None
    while time.monotonic() < deadline and daemon.poll() is None:
        current = {control: lab.read_text(target / control) for control in original}
        changed = [control for control in original if current[control] != original[control]]
        if changed:
            journal = read_json(daemon_state["journal"])
            ledger_ok, ledger = ledger_matches(
                daemon_state["ledger"], target_relative, changed, target_stat.st_ino
            )
            if journal and ledger_ok:
                journal_action = journal.get("action", {})
                journal_control = next((
                    control_name for action_name, control_name in (
                        ("MemoryLow", "memory.low"),
                        ("MemoryHigh", "memory.high"),
                        ("MemoryMax", "memory.max"),
                    ) if action_name in journal_action
                ), None)
                journal_identity = journal.get("identity", {})
                journal_matches = (
                    journal.get("status") == "applied"
                    and journal_identity.get("device") == target_stat.st_dev
                    and journal_identity.get("inode") == target_stat.st_ino
                    and journal_identity.get("control_inode") is not None
                    and all(
                        record.get("control_inode") == journal_identity.get("control_inode")
                        for record in ledger
                    )
                    and journal_control in changed
                )
                if journal_matches:
                    observed = {
                        "control": journal_control,
                        "value": current[journal_control],
                        "controls": current,
                        "journal": journal,
                        "ledger_records": ledger,
                        "observed_monotonic_s": time.monotonic(),
                    }
                    break
        time.sleep(0.01)

    if observed is None:
        return {"observed": None, "disable": None, "revoked": False, "restored": False}

    observation_deadline = time.monotonic() + args.revocation_observation_seconds
    autonomous_release = None
    while time.monotonic() < observation_deadline and daemon.poll() is None:
        current = {control: lab.read_text(target / control) for control in original}
        journal_exists = Path(daemon_state["journal"]).exists()
        ledger_path = Path(daemon_state["ledger"])
        ledger = read_json(ledger_path)
        ledger_empty = not ledger_path.exists() or (ledger is not None and ledger.get("records") == [])
        if all(current[name] == value for name, value in original.items()) and not journal_exists and ledger_empty:
            autonomous_release = {
                "controls": current,
                "journal_absent": not journal_exists,
                "ledger_empty_or_absent": ledger_empty,
                "observed_monotonic_s": time.monotonic(),
            }
            break
        time.sleep(0.01)

    disable = cli_json(binary, ["runtime", "disable", "--state-dir", str(state_dir), "--json"])
    authorization = read_json(state_dir / "authorization.json") or {}
    revoked = disable["returncode"] == 0 and bool(authorization.get("is_revoked"))
    restoration = None
    restored = False
    if revoked:
        restore_deadline = time.monotonic() + args.restore_timeout_seconds
        while time.monotonic() < restore_deadline and daemon.poll() is None:
            current = {control: lab.read_text(target / control) for control in original}
            journal_exists = Path(daemon_state["journal"]).exists()
            ledger_path = Path(daemon_state["ledger"])
            ledger = read_json(ledger_path)
            ledger_empty = not ledger_path.exists() or (ledger is not None and ledger.get("records") == [])
            controls_restored = all(current[name] == value for name, value in original.items())
            if controls_restored and not journal_exists and ledger_empty:
                restored = True
                restoration = {
                    "controls": current,
                    "journal_absent": not journal_exists,
                    "ledger_empty_or_absent": ledger_empty,
                    "observed_monotonic_s": time.monotonic(),
                }
                break
            time.sleep(0.01)
    return {
        "observed": observed,
        "disable": disable,
        "revoked": revoked,
        "restored": restored,
        "autonomous_release_before_revocation": autonomous_release,
        "restoration": restoration,
    }


def summarize_browser(path):
    payload = read_json(path) or {}
    rows = payload.get("rows", [])
    successful = [row for row in rows if row.get("status") == "ok"]
    elapsed = [row["elapsed_ms"] for row in successful]
    interaction = [row["interaction_ms"] for row in successful if isinstance(row.get("interaction_ms"), (int, float))]
    return {
        "executable_available": bool(rows) or shutil.which("google-chrome") is not None or shutil.which("chromium") is not None,
        "iterations": len(rows),
        "successful_iterations": len(successful),
        "dom_integrity_verified": bool(rows) and len(successful) == len(rows),
        "startup_navigation_ms": lab.summarize(elapsed),
        "javascript_interaction_ms": lab.summarize(interaction),
        "rows": rows,
    }


def stop_process(proc, timeout=8):
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def cleanup_cgroup(target):
    if not target.exists():
        return []
    issues = []
    kill = target / "cgroup.kill"
    if kill.exists():
        try:
            write_cgroup(target, "cgroup.kill", "1")
        except OSError as exc:
            issues.append(f"cgroup.kill: {exc}")
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        occupied = any(
            bool(lab.read_text(child / "cgroup.procs"))
            for child in (target / "foreground", target / "background")
            if child.exists()
        )
        if not occupied:
            break
        time.sleep(0.05)
    for child in (target / "foreground", target / "background"):
        if child.exists():
            try:
                child.rmdir()
            except OSError as exc:
                issues.append(f"remove {child.name}: {exc}")
    try:
        target.rmdir()
    except OSError as exc:
        issues.append(f"remove target: {exc}")
    return issues


def run(args):
    binary = str(Path(args.xynoos_bin).resolve())
    parent = Path(args.cgroup_parent).resolve()
    output = Path(args.out_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_key = f"{os.getpid()}-{int(time.time())}"
    state_dir = output / "state"
    state_dir.mkdir(mode=0o700, exist_ok=False)
    os.chmod(state_dir, 0o700)
    target = fg = bg = None
    worker = daemon = browser_proc = None
    compiler_procs = []
    monitor_thread = None
    monitor_result = {}
    server = None
    log_handle = None
    daemon_log = output / "daemon.json"
    browser_rows = output / "browser_rows.json"
    summary_path = output / "continuous_adaptive_summary.json"
    result = {
        "schema_version": 1,
        "classification": "IN_PROGRESS",
        "source_commit": os.environ.get("XYNOOS_SOURCE_COMMIT") or os.environ.get("GITHUB_SHA"),
        "kernel": lab.read_text("/proc/sys/kernel/osrelease"),
        "cgroup_parent": str(parent),
        "profile": {"memory_max_mib": args.memory_mib, "memory_swap_max_mib": 512, "cpu_quota": "4 CPUs", "worker_resident_mib": args.worker_mib},
        "production_path_used": False,
        "kernel_mutation_observed": False,
        "kernel_mutation_readback_verified": False,
        "durable_journal_and_ledger_readback_verified": False,
        "revocation_restoration_verified": False,
        "normal_shutdown_restoration": "NOT RUN as a separate lease scenario",
        "actual_memory_pressure_verified": False,
        "oom_events": None,
        "conventional_tuning_profile_qualified": False,
        "adaptive_effectiveness_qualified": False,
        "limitations": [
            "Delegated workload cgroup on a GitHub-hosted runner; not a constrained-memory guest or N5000 equivalent.",
            "One end-to-end trial is functional qualification, not a paired effectiveness comparison.",
            "This lab does not qualify production release readiness or stable performance claims.",
        ],
    }
    try:
        target, fg, bg, controls = setup_target(parent, run_key, args.memory_mib)
        target_text = str(target)
        target_relative = target_text.removeprefix("/sys/fs/cgroup/")
        target_stat = target.stat()
        original = {
            "memory.low": lab.read_text(target / "memory.low"),
            "memory.high": lab.read_text(target / "memory.high"),
        }
        result["target"] = {
            "path": target_text,
            "relative_path": target_relative,
            "device": target_stat.st_dev,
            "inode": target_stat.st_ino,
            "controls": controls,
            "original_controls": original,
            "foreground_cgroup": str(fg),
            "background_cgroup": str(bg),
        }
        before = stats_snapshot(target)
        (output / "preflight.json").write_text(json.dumps({"target": result["target"], "telemetry": before}, indent=2), encoding="utf-8")

        grant = cli_json(binary, [
            "runtime", "grant", "--authorize", "--target", target_text,
            "--confirm-target", target_text, "--control", "memory.low",
            "--control", "memory.high", "--validity-seconds", "180",
            "--state-dir", str(state_dir), "--json",
        ])
        result["grant"] = grant
        grant_json = grant.get("json") or {}
        grant_identity = grant_json.get("target_identity") or {}
        result["grant_exact_target_verified"] = (
            grant["returncode"] == 0
            and grant_json.get("status") == "created"
            and grant_identity.get("path") == target_relative
            and grant_identity.get("device") == target_stat.st_dev
            and grant_identity.get("inode") == target_stat.st_ino
            and set(grant_json.get("allowed_controls", [])) == {"memory.low", "memory.high"}
        )
        if not result["grant_exact_target_verified"]:
            raise RuntimeError("exact-target CLI grant did not pass identity and scope readback")

        worker_code = worker_source(args.worker_mib)
        result["worker_source_sha256"] = hashlib.sha256(worker_code.encode()).hexdigest()
        worker = lab.spawn_in_cgroup(bg, [sys.executable, "-u", "-c", worker_code])
        wait_for_worker(worker)
        ready = stats_snapshot(target)
        result["worker_ready"] = True
        result["memory_after_worker_ready"] = ready
        result["resident_worker_verified"] = (
            ready["memory_current_bytes"] is not None
            and ready["memory_current_bytes"] >= args.worker_mib * MiB * 0.70
            and lab.process_is_in_cgroup(worker.pid, bg)
        )
        if not result["resident_worker_verified"]:
            raise RuntimeError("worker did not prove resident touched pages inside its assigned cgroup")

        browser = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
        compiler = shutil.which("gcc") or shutil.which("cc")
        if not browser:
            raise RuntimeError("real Chromium/Chrome executable is unavailable")
        if not compiler:
            raise RuntimeError("real GCC/cc compiler executable is unavailable")
        result["executables"] = {
            "browser": browser,
            "browser_version": lab.command_version(browser),
            "compiler": compiler,
            "compiler_version": lab.command_version(compiler),
        }
        server, port = lab.start_local_http_server()
        browser_url = f"http://127.0.0.1:{port}/"
        helper = output / "browser_loop.py"
        helper.write_text(browser_loop_source(), encoding="utf-8")

        daemon_state = {
            "auth": str(state_dir / "authorization.json"),
            "journal": str(state_dir / "transaction_journal.json"),
            "ledger": str(state_dir / "active_interventions.json"),
        }
        daemon_argv = [
            binary, "daemon", "--mode", "continuous-adaptive", "--interval-ms", "500",
            "--max-cycles", str(args.max_cycles), "--no-pid-file",
            "--auth-file", daemon_state["auth"], "--cgroup-target", target_text,
            "--journal-file", daemon_state["journal"],
            "--active-interventions-file", daemon_state["ledger"],
        ]
        log_handle = open(daemon_log, "w", encoding="utf-8")
        started = time.monotonic()
        daemon = subprocess.Popen(daemon_argv, stdout=log_handle, stderr=subprocess.STDOUT, start_new_session=True)
        lab.ACTIVE_PROCESSES.add(daemon)
        result["daemon"] = {"argv": daemon_argv, "pid": daemon.pid, "started_monotonic_s": started}
        daemon_metrics_start = lab.parse_proc_metrics(daemon.pid)
        daemon_cpu_start = lab.process_cpu_runtimes_ns(daemon.pid)
        time.sleep(0.3)
        if daemon.poll() is not None:
            log_handle.flush()
            raise RuntimeError(f"continuous-adaptive daemon exited during startup: {lab.read_text(daemon_log)}")

        def monitor_runtime():
            try:
                monitor_result.update(monitor_and_revoke(
                    binary, target, original, target_relative, target_stat,
                    state_dir, daemon_state, daemon, args,
                ))
            except Exception as exc:
                monitor_result["error"] = f"{type(exc).__name__}: {exc}"

        monitor_thread = threading.Thread(target=monitor_runtime, name="lease-readback", daemon=True)
        monitor_thread.start()
        result["mutation_monitor_started_monotonic_s"] = time.monotonic()

        browser_proc = lab.spawn_in_cgroup(fg, [sys.executable, str(helper), browser, browser_url, str(output), str(browser_rows), str(args.browser_iterations), str(args.browser_deadline_seconds)])
        result["browser_process_cgroup_verified"] = lab.process_is_in_cgroup(browser_proc.pid, fg)
        source_path = output / "compile_corpus.c"
        result["compiler_input_sha256"] = lab.write_compilation_corpus(source_path, function_count=args.compiler_functions)
        compiler_records = []
        for index in range(args.compiler_repetitions):
            binary_out = output / f"compile-output-{index}"
            compile_start = time.monotonic()
            proc = lab.spawn_in_cgroup(bg, [compiler, "-O2", str(source_path), "-o", str(binary_out)])
            compiler_procs.append(proc)
            stdout, stderr = lab.communicate_bounded(proc, 60, f"GCC corpus compile {index}")
            elapsed = time.monotonic() - compile_start
            output_hash = hashlib.sha256(binary_out.read_bytes()).hexdigest() if binary_out.is_file() else None
            compiler_records.append({
                "iteration": index,
                "returncode": proc.returncode,
                "elapsed_ms": round(elapsed * 1000.0, 3),
                "output_sha256": output_hash,
                "output_size_bytes": binary_out.stat().st_size if binary_out.is_file() else None,
                "completed_monotonic_s": time.monotonic(),
                "stderr_tail": stderr.decode(errors="replace")[-500:],
            })
        result["compiler"] = {
            "records": compiler_records,
            "successful_repetitions": sum(1 for record in compiler_records if record["returncode"] == 0 and record["output_sha256"]),
            "input_sha256": result["compiler_input_sha256"],
            "all_outputs_identical": len({record["output_sha256"] for record in compiler_records if record["output_sha256"]}) == 1,
        }

        monitor_thread.join(
            args.runtime_deadline_seconds + args.revocation_observation_seconds
            + args.restore_timeout_seconds + 5
        )
        if monitor_thread.is_alive():
            raise RuntimeError("independent lease readback monitor exceeded its bounded deadline")
        if monitor_result.get("error"):
            raise RuntimeError(f"independent lease readback monitor failed: {monitor_result['error']}")
        observed = monitor_result.get("observed")
        applied_control = observed.get("control") if observed else None
        applied_value = observed.get("value") if observed else None
        mutation_snapshot = None
        if observed:
            mutation_snapshot = {
                "controls": observed["controls"],
                "journal": observed["journal"],
                "ledger_records": observed["ledger_records"],
                "observed_monotonic_s": observed["observed_monotonic_s"],
            }
        result["lease_monitor"] = monitor_result

        result["production_path_used"] = True
        result["kernel_mutation_observed"] = applied_control is not None
        result["kernel_mutation_readback_verified"] = applied_control is not None and mutation_snapshot is not None
        result["durable_journal_and_ledger_readback_verified"] = result["kernel_mutation_readback_verified"]
        if mutation_snapshot:
            result["intervention"] = {
                "control": applied_control,
                "original_value": original[applied_control],
                "applied_value_readback": applied_value,
                "journal_and_ledger": mutation_snapshot,
                "time_to_apply_s": round(mutation_snapshot["observed_monotonic_s"] - started, 3),
            }
        disable = monitor_result.get("disable")
        if disable is None:
            disable = cli_json(binary, ["runtime", "disable", "--state-dir", str(state_dir), "--json"])
        result["disable"] = disable
        authorization = read_json(state_dir / "authorization.json") or {}
        result["authorization_revoked_readback"] = bool(authorization.get("is_revoked"))
        result["revocation_restoration_verified"] = (
            result["kernel_mutation_observed"]
            and result["authorization_revoked_readback"]
            and bool(monitor_result.get("revoked"))
            and bool(monitor_result.get("restored"))
        )
        result["restoration_readback"] = monitor_result.get("restoration")

        daemon_metrics_end = lab.parse_proc_metrics(daemon.pid) if daemon.poll() is None else None
        daemon_cpu_end = lab.process_cpu_runtimes_ns(daemon.pid) if daemon.poll() is None else None
        daemon_cpu_elapsed = max(0.0, time.monotonic() - started)
        daemon_cpu_ns = None
        if daemon_cpu_start is not None and daemon_cpu_end is not None:
            daemon_cpu_ns = sum(
                max(0, daemon_cpu_end.get(tid, 0) - start_ns)
                for tid, start_ns in daemon_cpu_start.items()
            ) + sum(value for tid, value in daemon_cpu_end.items() if tid not in daemon_cpu_start)
        stop_process(daemon)
        if daemon is not None:
            lab.ACTIVE_PROCESSES.discard(daemon)
            result["daemon"]["returncode"] = daemon.returncode
        log_handle.flush()
        log_handle.close()
        daemon_diag = read_json(daemon_log)
        result["daemon_diagnostics"] = daemon_diag

        if not result["kernel_mutation_observed"]:
            result["policy_or_safety_outcome"] = {
                "recommendation": (daemon_diag or {}).get("last_recommendation"),
                "last_error": (daemon_diag or {}).get("last_error"),
                "cycles_completed": (daemon_diag or {}).get("cycles_completed"),
                "cycles_failed": (daemon_diag or {}).get("cycles_failed"),
                "final_control_readback": {control: lab.read_text(target / control) for control in original},
            }

        if worker is not None and worker.poll() is None:
            stop_process(worker)
        worker_stdout, worker_stderr = (b"", b"")
        if worker is not None:
            try:
                worker_stdout, worker_stderr = worker.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                lab.terminate_process(worker)
            else:
                lab.ACTIVE_PROCESSES.discard(worker)
        worker_text = worker_stdout.decode(errors="replace")
        progress_lines = [line for line in worker_text.splitlines() if line.startswith("PROGRESS:")]
        progress_monotonic = []
        for line in progress_lines:
            fields = line.split(":")
            if len(fields) >= 4:
                try:
                    progress_monotonic.append(float(fields[3]))
                except ValueError:
                    continue
        result["background_progress"] = {
            "cycles_completed": len(progress_lines),
            "first": progress_lines[0] if progress_lines else None,
            "last": progress_lines[-1] if progress_lines else None,
            "progress_timestamps_monotonic_s": progress_monotonic,
            "stopped_cleanly": any(line.startswith("STOPPED:") for line in worker_text.splitlines()),
            "stderr_tail": worker_stderr.decode(errors="replace")[-500:],
        }
        if browser_proc is not None:
            if browser_proc.poll() is None:
                stop_process(browser_proc)
            try:
                browser_out, browser_err = browser_proc.communicate(timeout=5)
                result["browser_process_returncode"] = browser_proc.returncode
                result["browser_process_stdout_tail"] = browser_out.decode(errors="replace")[-2000:]
                result["browser_process_stderr_tail"] = browser_err.decode(errors="replace")[-1000:]
            except subprocess.TimeoutExpired:
                lab.terminate_process(browser_proc)
            else:
                lab.ACTIVE_PROCESSES.discard(browser_proc)
        for proc in compiler_procs:
            if proc.poll() is None:
                stop_process(proc)

        after = stats_snapshot(target)
        result["telemetry_after"] = after
        before_psi = before.get("memory_pressure") or {}
        after_psi = after.get("memory_pressure") or {}
        psi_some_delta = None
        psi_full_delta = None
        for kind, key in (("some", "psi_some_total_delta_us"), ("full", "psi_full_total_delta_us")):
            old_total = (before_psi.get(kind) or {}).get("total_us")
            new_total = (after_psi.get(kind) or {}).get("total_us")
            delta = max(0, new_total - old_total) if isinstance(old_total, int) and isinstance(new_total, int) else None
            result[key] = delta
            if kind == "some":
                psi_some_delta = delta
            else:
                psi_full_delta = delta
        result["memory_events_delta"] = deltas(before.get("memory_events", {}), after.get("memory_events", {}), ["low", "high", "max", "oom", "oom_kill", "oom_group_kill"])
        result["target_memory_stat_delta"] = deltas(before.get("memory_stat", {}), after.get("memory_stat", {}), ["pgfault", "pgmajfault", "pgscan", "pgsteal", "pswpin", "pswpout", "workingset_refault_anon", "workingset_refault_file"])
        result["host_vmstat_delta"] = deltas(before.get("vmstat", {}), after.get("vmstat", {}), ["pgmajfault", "pswpin", "pswpout"])
        result["zram_mm_stat_host_aggregate_delta"] = {
            device: [new - old for old, new in zip(before["zram"][device]["mm_stat"], values["mm_stat"])]
            for device, values in after["zram"].items()
            if device in before["zram"]
            and before["zram"][device].get("mm_stat")
            and values.get("mm_stat")
            and len(before["zram"][device]["mm_stat"]) == len(values["mm_stat"])
        }
        result["zram_delta_scope_note"] = "System-wide zram mm_stat delta; not attributed to this cgroup alone."
        before_swap = {entry["filename"]: entry for entry in before.get("swaps", [])}
        result["active_swap_used_kib_delta"] = {
            entry["filename"]: entry["used_kib"] - before_swap[entry["filename"]]["used_kib"]
            for entry in after.get("swaps", [])
            if entry["filename"] in before_swap
        }
        result["actual_memory_pressure_verified"] = (
            isinstance(psi_some_delta, int) and psi_some_delta > 0
            and (result["memory_events_delta"].get("high", 0) > 0
                 or result["memory_events_delta"].get("max", 0) > 0
                 or (after.get("memory_swap_peak_bytes") or 0) > 0
                 or result["host_vmstat_delta"].get("pgmajfault", 0) > 0)
        )
        result["oom_events"] = sum(result["memory_events_delta"].get(name, 0) for name in ("oom", "oom_kill", "oom_group_kill"))
        result["workload_results"] = {
            "browser": summarize_browser(browser_rows),
            "compiler": result.get("compiler"),
            "background_worker": result.get("background_progress"),
        }
        applied_at = (result.get("intervention") or {}).get("journal_and_ledger", {}).get("observed_monotonic_s")
        restored_at = (
            (result.get("lease_monitor", {}).get("autonomous_release_before_revocation") or {}).get("observed_monotonic_s")
            or (result.get("restoration_readback") or {}).get("observed_monotonic_s")
        )
        def progressed_during_lease(timestamp):
            return applied_at is not None and restored_at is not None and applied_at <= timestamp <= restored_at

        result["workload_progress_during_intervention"] = {
            "background_worker": bool(any(progressed_during_lease(ts) for ts in progress_monotonic)),
            "browser_task_completion": bool(any(
                progressed_during_lease(row.get("completed_monotonic_s", 0))
                for row in result["workload_results"]["browser"]["rows"]
                if row.get("status") == "ok"
            )),
            "compiler_completion": bool(any(
                progressed_during_lease(record.get("completed_monotonic_s", 0))
                for record in compiler_records if record.get("returncode") == 0
            )),
        }
        result["runtime"] = {
            "rss_bytes": (daemon_diag or {}).get("rss_bytes"),
            "rss_within_budget": (daemon_diag or {}).get("rss_within_budget"),
            "rss_kib_at_start": daemon_metrics_start.get("rss_kib"),
            "peak_rss_kib_at_end": (daemon_metrics_end or {}).get("peak_rss_kib"),
            "pss_kib_at_start": daemon_metrics_start.get("pss_kib"),
            "pss_kib_at_end": (daemon_metrics_end or {}).get("pss_kib"),
            "cpu_time_ns": daemon_cpu_ns,
            "cpu_pct_one_logical_cpu": daemon_cpu_ns / 1_000_000_000 / daemon_cpu_elapsed * 100.0 if daemon_cpu_ns is not None and daemon_cpu_elapsed > 0 else None,
            "cycles_completed": (daemon_diag or {}).get("cycles_completed"),
            "cycles_failed": (daemon_diag or {}).get("cycles_failed"),
            "last_error": (daemon_diag or {}).get("last_error"),
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
        result["daemon_shutdown_after_revocation_cleanly"] = (
            result["authorization_revoked_readback"]
            and result["daemon"].get("returncode") == 0
            and (not result["kernel_mutation_observed"] or result["revocation_restoration_verified"])
        )

        clean_workloads = (
            result.get("resident_worker_verified")
            and result["background_progress"]["cycles_completed"] > 0
            and result.get("compiler", {}).get("successful_repetitions", 0) == args.compiler_repetitions
            and result["workload_results"]["browser"]["successful_iterations"] > 0
            and result["oom_events"] == 0
        )
        disable_succeeded = result["disable"].get("returncode") == 0
        if not disable_succeeded or not result["authorization_revoked_readback"]:
            result["classification"] = "FAIL_AUTHORIZATION_REVOCATION"
        elif result["kernel_mutation_observed"] and result["revocation_restoration_verified"] and clean_workloads and result["actual_memory_pressure_verified"]:
            result["classification"] = "PASS_FUNCTIONAL_PRODUCTION_PATH"
        elif result["actual_memory_pressure_verified"] and result["production_path_used"] and not result["kernel_mutation_observed"] and clean_workloads:
            result["classification"] = "INCONCLUSIVE_NO_PRODUCTION_INTERVENTION"
        elif not result["actual_memory_pressure_verified"]:
            result["classification"] = "INCONCLUSIVE_PRESSURE_NOT_ESTABLISHED"
        else:
            result["classification"] = "FAIL_RUNTIME_OR_WORKLOAD_VALIDATION"
        result["adaptive_effectiveness_qualified"] = False
        result["effectiveness_note"] = "Functional path evidence only; no paired configuration comparison or causal workload-effect estimate was run."
        if result["classification"] == "FAIL_RUNTIME_OR_WORKLOAD_VALIDATION":
            raise RuntimeError("continuous-adaptive functional validation failed its required readbacks")
        if result["oom_events"]:
            result["classification"] = "FAIL_OOM_OBSERVED"
            raise RuntimeError("disposable cgroup OOM occurred during adaptive CLI qualification")
        return result
    except Exception as exc:
        result["classification"] = "FAIL_LAB_EXECUTION"
        result["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        if server is not None:
            server.shutdown()
        if browser_proc is not None:
            stop_process(browser_proc)
        for proc in compiler_procs:
            stop_process(proc)
        if worker is not None:
            stop_process(worker)
        if daemon is not None:
            stop_process(daemon)
            lab.ACTIVE_PROCESSES.discard(daemon)
        if monitor_thread is not None and monitor_thread.is_alive():
            monitor_thread.join(args.revocation_observation_seconds + 20)
            if monitor_thread.is_alive():
                result["cleanup_error"] = "lease readback monitor did not stop before disposable cgroup cleanup"
                result["classification"] = "FAIL_MONITOR_CLEANUP"
        if log_handle is not None and not log_handle.closed:
            log_handle.flush()
            log_handle.close()
        if target is not None:
            cleanup_errors = cleanup_cgroup(target)
            result["cgroup_cleanup_errors"] = cleanup_errors
            if cleanup_errors:
                result["classification"] = "FAIL_DISPOSABLE_CGROUP_CLEANUP"
        try:
            summary_path.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cgroup-parent", required=True)
    parser.add_argument("--xynoos-bin", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--memory-mib", type=int, default=384)
    parser.add_argument("--worker-mib", type=int, default=320)
    parser.add_argument("--max-cycles", type=int, default=200)
    parser.add_argument("--runtime-deadline-seconds", type=float, default=48)
    parser.add_argument("--restore-timeout-seconds", type=float, default=8)
    parser.add_argument("--revocation-observation-seconds", type=float, default=4.0)
    parser.add_argument("--browser-iterations", type=int, default=20)
    parser.add_argument("--browser-deadline-seconds", type=float, default=40)
    parser.add_argument("--compiler-functions", type=int, default=2000)
    parser.add_argument("--compiler-repetitions", type=int, default=20)
    args = parser.parse_args()
    if args.memory_mib < args.worker_mib + 32 or args.worker_mib < 64:
        parser.error("memory limit must leave at least 32 MiB above a worker of at least 64 MiB")
    if args.max_cycles <= 0 or args.browser_iterations <= 0 or args.compiler_repetitions <= 0:
        parser.error("cycle and workload repetition counts must be positive")
    result = {}
    try:
        result = run(args)
    except Exception as exc:
        result.setdefault("classification", "FAIL_LAB_EXECUTION")
        result["error"] = f"{type(exc).__name__}: {exc}"
        print(json.dumps(result, indent=2, sort_keys=True), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if str(result.get("classification", "")).startswith("FAIL") else 0


if __name__ == "__main__":
    sys.exit(main())
