#!/usr/bin/env python3
"""Sample one live HyperCore daemon process for a bounded reliability soak."""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CSV_FIELDS = [
    "sample_number",
    "timestamp_utc",
    "elapsed_seconds",
    "pid",
    "state",
    "process_start_ticks",
    "rss_kib",
    "pss_kib",
    "voluntary_context_switches",
    "nonvoluntary_context_switches",
    "fd_count",
    "utime_ticks",
    "stime_ticks",
]


def parse_proc_stat(contents: str, expected_pid: int | None = None) -> dict[str, int | str]:
    """Parse Linux proc stat while allowing spaces and parentheses in comm."""
    left, separator, right = contents.strip().partition(" (")
    if not separator or not left.isdecimal():
        raise ValueError("malformed proc stat PID/command prefix")
    pid = int(left)
    if expected_pid is not None and pid != expected_pid:
        raise ValueError(f"proc stat PID mismatch: expected {expected_pid}, got {pid}")

    _comm, closing, remainder = right.rpartition(")")
    if not closing:
        raise ValueError("malformed proc stat command terminator")
    fields = remainder.strip().split()  # starts at field 3 (state)
    if len(fields) < 20:
        raise ValueError("proc stat is missing fields through starttime")

    try:
        return {
            "pid": pid,
            "state": fields[0],
            "utime_ticks": int(fields[11]),  # field 14
            "stime_ticks": int(fields[12]),  # field 15
            "process_start_ticks": int(fields[19]),  # field 22
        }
    except ValueError as exc:
        raise ValueError("proc stat contains a nonnumeric counter") from exc


def parse_pid_lock(contents: str, expected_pid: int) -> dict[str, Any]:
    """Validate the daemon's compatibility PID line and durable identity record."""
    lines = contents.splitlines()
    if len(lines) < 2:
        raise ValueError("PID lock is missing its JSON identity record")
    try:
        line_pid = int(lines[0].strip())
    except ValueError as exc:
        raise ValueError("PID lock first line is not a numeric PID") from exc
    if line_pid != expected_pid:
        raise ValueError(f"PID lock PID mismatch: expected {expected_pid}, got {line_pid}")

    try:
        record = json.loads(lines[1])
    except json.JSONDecodeError as exc:
        raise ValueError("PID lock second line is not a JSON identity record") from exc
    if not isinstance(record, dict):
        raise ValueError("PID lock identity record must be a JSON object")
    if record.get("pid") != expected_pid:
        raise ValueError("PID lock JSON identity PID does not match the expected process")
    start_ticks = record.get("start_ticks")
    if isinstance(start_ticks, bool) or not isinstance(start_ticks, int) or start_ticks < 0:
        raise ValueError("PID lock JSON identity has no valid process start time")
    boot_id = record.get("boot_id")
    if boot_id is not None and (not isinstance(boot_id, str) or not boot_id):
        raise ValueError("PID lock JSON identity has an invalid boot ID")
    return record


def parse_status(contents: str) -> dict[str, int]:
    """Read required RSS and context-switch counters from proc status text."""
    values: dict[str, int] = {}
    wanted = {
        "VmRSS": "rss_kib",
        "voluntary_ctxt_switches": "voluntary_context_switches",
        "nonvoluntary_ctxt_switches": "nonvoluntary_context_switches",
    }
    for line in contents.splitlines():
        key, separator, value = line.partition(":")
        if separator and key in wanted:
            numbers = value.split()
            if not numbers or not numbers[0].isdecimal():
                raise ValueError(f"invalid {key} value in proc status")
            values[wanted[key]] = int(numbers[0])
    missing = set(wanted.values()) - values.keys()
    if missing:
        raise ValueError(f"proc status is missing required values: {sorted(missing)}")
    return values


def read_process_sample(pid: int, elapsed: float, proc_root: Path = Path("/proc")) -> dict[str, Any]:
    process_dir = proc_root / str(pid)
    stat_before = parse_proc_stat((process_dir / "stat").read_text(), expected_pid=pid)
    if stat_before["state"] in {"Z", "X"}:
        raise RuntimeError(f"daemon exited during soak (proc state {stat_before['state']})")

    status = parse_status((process_dir / "status").read_text())
    smaps_lines = (process_dir / "smaps_rollup").read_text().splitlines()
    pss_kib: int | None = None
    for line in smaps_lines:
        key, separator, value = line.partition(":")
        if separator and key == "Pss":
            numbers = value.split()
            if numbers and numbers[0].isdecimal():
                pss_kib = int(numbers[0])
                break
    if pss_kib is None:
        raise ValueError("smaps_rollup is missing a valid Pss value")

    fd_count = len(os.listdir(process_dir / "fd"))
    stat_after = parse_proc_stat((process_dir / "stat").read_text(), expected_pid=pid)
    if stat_after["process_start_ticks"] != stat_before["process_start_ticks"]:
        raise RuntimeError("daemon PID was reused during sampling")

    return {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(elapsed, 3),
        "pid": pid,
        "state": stat_after["state"],
        "process_start_ticks": stat_after["process_start_ticks"],
        "rss_kib": status["rss_kib"],
        "pss_kib": pss_kib,
        "voluntary_context_switches": status["voluntary_context_switches"],
        "nonvoluntary_context_switches": status["nonvoluntary_context_switches"],
        "fd_count": fd_count,
        "utime_ticks": stat_after["utime_ticks"],
        "stime_ticks": stat_after["stime_ticks"],
    }


def percentile(values: list[int], percentile_value: float) -> int:
    ordered = sorted(values)
    index = max(0, math.ceil(percentile_value * len(ordered)) - 1)
    return ordered[index]


def summarize_samples(samples: list[dict[str, Any]], requested_seconds: int, clock_ticks: int) -> dict[str, Any]:
    if len(samples) < 2:
        raise ValueError("at least two process samples are required")
    elapsed = samples[-1]["elapsed_seconds"] - samples[0]["elapsed_seconds"]
    if elapsed <= 0:
        raise ValueError("sample duration must be positive")

    rss = [int(row["rss_kib"]) for row in samples]
    pss = [int(row["pss_kib"]) for row in samples]
    fd_counts = [int(row["fd_count"]) for row in samples]
    first_cpu = int(samples[0]["utime_ticks"]) + int(samples[0]["stime_ticks"])
    last_cpu = int(samples[-1]["utime_ticks"]) + int(samples[-1]["stime_ticks"])
    cpu_seconds = max(0, last_cpu - first_cpu) / clock_ticks

    return {
        "requested_duration_seconds": requested_seconds,
        "sampled_duration_seconds": round(elapsed, 3),
        "sample_count": len(samples),
        "first_sample_elapsed_seconds": samples[0]["elapsed_seconds"],
        "last_sample_elapsed_seconds": samples[-1]["elapsed_seconds"],
        "process_start_ticks": samples[0]["process_start_ticks"],
        "rss_kib": {
            "min": min(rss),
            "median": statistics.median(rss),
            "p95": percentile(rss, 0.95),
            "max": max(rss),
        },
        "pss_kib": {
            "min": min(pss),
            "median": statistics.median(pss),
            "p95": percentile(pss, 0.95),
            "max": max(pss),
        },
        "cpu_seconds": round(cpu_seconds, 4),
        "average_cpu_percent_one_logical_cpu": round(cpu_seconds / elapsed * 100, 5),
        "fd_count": {
            "first": fd_counts[0],
            "max": max(fd_counts),
            "last": fd_counts[-1],
            "growth": fd_counts[-1] - fd_counts[0],
        },
        "context_switch_deltas": {
            "voluntary": int(samples[-1]["voluntary_context_switches"])
            - int(samples[0]["voluntary_context_switches"]),
            "nonvoluntary": int(samples[-1]["nonvoluntary_context_switches"])
            - int(samples[0]["nonvoluntary_context_switches"]),
        },
    }


def sample_process(
    pid: int,
    duration_seconds: int,
    interval_seconds: int,
    csv_path: Path,
    expected_start_ticks: int | None = None,
) -> dict[str, Any]:
    if pid <= 0 or duration_seconds <= 0 or interval_seconds <= 0:
        raise ValueError("PID, duration and sample interval must be positive")

    samples: list[dict[str, Any]] = []
    start = time.monotonic()
    deadline = start + duration_seconds
    next_sample = start
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    with csv_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        while True:
            now = time.monotonic()
            elapsed = now - start
            row = read_process_sample(pid, elapsed)
            if expected_start_ticks is not None and row["process_start_ticks"] != expected_start_ticks:
                raise RuntimeError("daemon process identity changed before or during sampling")
            row["sample_number"] = len(samples) + 1
            samples.append(row)
            writer.writerow(row)
            output.flush()

            if now >= deadline:
                break
            next_sample += interval_seconds
            time.sleep(max(0.0, min(next_sample, deadline) - time.monotonic()))

    summary = summarize_samples(samples, duration_seconds, os.sysconf("SC_CLK_TCK"))
    if summary["sampled_duration_seconds"] < duration_seconds - 1:
        raise RuntimeError("sampler ended before the requested duration")
    summary["sample_interval_seconds"] = interval_seconds
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, required=True)
    parser.add_argument("--duration-seconds", type=int, required=True)
    parser.add_argument("--interval-seconds", type=int, default=15)
    parser.add_argument("--expected-start-ticks", type=int)
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()

    summary = sample_process(
        args.pid,
        args.duration_seconds,
        args.interval_seconds,
        args.csv,
        expected_start_ticks=args.expected_start_ticks,
    )
    args.summary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
