#!/usr/bin/env python3
"""Validate completed delegated-cgroup workload trials without claiming production efficacy."""
import argparse
import collections
import json
from pathlib import Path
import re


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_dir", type=Path)
    parser.add_argument("--expected-trials", type=int, default=5)
    args = parser.parse_args()
    results = args.results_dir

    preflight = json.loads((results / "lab_preflight.json").read_text())
    report = json.loads((results / "lab_summary.json").read_text())
    records = [
        json.loads(line)
        for line in (results / "trial_records.jsonl").read_text().splitlines()
        if line.strip()
    ]

    require(preflight["active_zram"], "active zram baseline is missing")
    for device, zram in preflight["active_zram"].items():
        require(zram["disksize_bytes"] > 0 and zram["size_kib"] > 0, f"zram size is unavailable for {device}")
        require(isinstance(zram["priority"], int), f"zram priority is unavailable for {device}")
        require(bool(re.search(r"\[[^]]+\]", zram["compression_algorithm"])), f"selected zram algorithm is not recorded for {device}")
        require(zram["mm_stat"] is not None, f"zram statistics are unavailable for {device}")

    profile_names = list(preflight["profiles"])
    require(profile_names == ["profile_b_4cpu_384mib_workload_cgroup"], f"unexpected qualification profiles: {profile_names}")
    workloads = {"interactive_probe", "dev_compile", "mixed_multitask", "browser_headless"}
    candidates = {
        "baseline_a_std_linux",
        "baseline_b_zram_or_swap",
        "candidate_c_observe_only",
        "candidate_d_advisory",
        "candidate_e_old_transactional",
        "candidate_e_new_transactional",
    }
    expected_per_key = args.expected_trials
    counts = collections.Counter((r["profile"], r["workload"], r["candidate"]) for r in records)
    expected_keys = {
        (profile_names[0], workload, candidate)
        for workload in workloads
        for candidate in candidates
    }
    require(set(counts) == expected_keys, f"missing or unexpected profile/workload/candidate combinations: {set(counts) ^ expected_keys}")
    require(all(counts[key] == expected_per_key for key in expected_keys), f"each pair requires {expected_per_key} trials; actual counts: {counts}")

    for record in records:
        identity = f"{record['profile']}/{record['workload']}/{record['candidate']}/trial-{record['trial']}"
        if record["workload"] != "dev_compile":
            require(record["fg_ok"], f"foreground workload failed: {identity}")
        require(record["bg_ok"], f"background workload failed: {identity}")
        require(record["background_worker_completion_verified"], f"background memory worker did not complete: {identity}")
        require(record["background_worker_progress"] == ["PROGRESS:1", "PROGRESS:2"], f"background progress evidence is incomplete: {identity}")
        require(record["cgroup_controls_readback_verified"], f"cgroup limit readback missing: {identity}")
        require(record["cgroup_process_membership_verified"], f"cgroup process membership readback missing: {identity}")
        require(record["mem_psi_scope"] == "trial_cgroup_v2", f"PSI scope is not trial-local: {identity}")
        require(record["session_memory_max_bytes"] == 384 * 1024**2, f"memory.max readback mismatch: {identity}")
        require(record["session_cpu_max"] == "400000 100000", f"cpu.max readback mismatch: {identity}")
        require(record["fg_oom_events"] == 0 and record["bg_oom_events"] == 0, f"workload cgroup OOM event: {identity}")
        events = record["session_memory_events_delta"]
        require(events.get("oom", 0) == 0 and events.get("oom_kill", 0) == 0, f"session cgroup OOM event: {identity}")
        if record["candidate"].startswith("candidate_e_"):
            require(record["benchmark_lease_path_used"], f"expected benchmark lease path: {identity}")
            require(record["benchmark_lease_mutation_readback_verified"], f"benchmark lease mutation readback failed: {identity}")
            require(record["benchmark_lease_restored"] is True, f"benchmark lease restoration failed: {identity}")
        else:
            require(record["benchmark_lease_path_used"] is False, f"unexpected lease path: {identity}")
        if record["candidate"] in ("candidate_c_observe_only", "candidate_d_advisory"):
            require(record["daemon_rss_kib"] is not None, f"daemon RSS sample is missing: {identity}")
            require(record["daemon_peak_rss_kib"] is not None, f"daemon peak RSS sample is missing: {identity}")
            require(record["daemon_pss_kib"] is not None, f"daemon PSS sample is missing: {identity}")
            require(record["daemon_cpu_time_ns"] is not None and record["daemon_cpu_time_ns"] > 0, f"daemon CPU runtime sample is unresolved: {identity}")
            require(record["daemon_cpu_seconds"] is not None, f"daemon CPU time sample is missing: {identity}")
            require(record["daemon_cpu_pct_one_logical_cpu"] is not None, f"daemon CPU percentage sample is missing: {identity}")
        if record["workload"] in ("dev_compile", "mixed_multitask"):
            require(record["compiler_ok"] is True, f"background compiler workload failed: {identity}")
            require(record["compiler_input_sha256"] and record["compiler_output_sha256"], f"compiler input/output identity missing: {identity}")
        if record["workload"] == "browser_headless":
            require(record["browser_dom_verified"] is True, f"browser JavaScript output was not verified: {identity}")
            require(record["browser_page_input_sha256"], f"browser input identity missing: {identity}")
            require(record["browser_interaction_latency_ms"]["n"] == 3, f"browser did not complete three repeated interaction runs: {identity}")

    env = report["environment"]
    require(env["zram_active"] and env["active_zram_state_observed"], "summary did not retain the active zram state")
    require(env["conventional_tuning_profile_qualified"] is False, "active zram alone must not qualify a full conventional tuning profile")
    require(env["laboratory_scope"] == "delegated_workload_cgroup_v2", "laboratory scope is not explicit")
    require(env["complete_constrained_guest_established"] is False, "workload cgroup must not be reported as a complete constrained guest")
    require(env["production_adaptive_runtime_qualified"] is False, "benchmark lease is not the production adaptive runtime")
    require(report["configuration_comparison_valid"] is False, "A/B configuration states are not verified as distinct")
    require(report["production_runtime_path_used"] is False, "benchmark lease must not be reported as production runtime")
    require(report["comparative_effectiveness_qualification"].startswith("INCONCLUSIVE_"), "A/B and production effectiveness must remain inconclusive")
    evidence = env["memory_pressure_evidence"]
    for key in ("cgroup_memory_psi_some", "cgroup_memory_psi_full", "cgroup_high_events", "cgroup_swap_peak", "cgroup_reclaim"):
        require(evidence.get(key) is True, f"required measured cgroup pressure evidence is missing: {key}")

    print(f"Validated {len(records)} completed workload trials across {len(workloads)} workloads and {expected_per_key} repetitions.")
    print(f"Measured cgroup memory pressure: {env['memory_pressure_observed']} ({env['memory_pressure_evidence']})")
    print("Kernel lease readback/restoration was exercised through the benchmark lease helper only; production adaptive effectiveness remains unqualified.")


if __name__ == "__main__":
    main()
