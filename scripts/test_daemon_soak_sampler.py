import csv
import tempfile
import unittest
from pathlib import Path

from daemon_soak_sampler import (
    CSV_FIELDS,
    parse_pid_lock,
    parse_proc_stat,
    parse_status,
    read_process_sample,
    summarize_samples,
)


def proc_stat(pid: int, comm: str, state: str = "S", utime: int = 101, stime: int = 202, start: int = 303) -> str:
    fields = ["0"] * 50  # fields 3 through 52
    fields[0] = state
    fields[11] = str(utime)  # field 14
    fields[12] = str(stime)  # field 15
    fields[19] = str(start)  # field 22
    return f"{pid} ({comm}) " + " ".join(fields)


class DaemonSoakSamplerTests(unittest.TestCase):
    def test_proc_stat_handles_spaces_and_parentheses_in_comm(self) -> None:
        parsed = parse_proc_stat(proc_stat(42, "worker (rustc)", utime=17, stime=9, start=1234), 42)
        self.assertEqual(parsed["pid"], 42)
        self.assertEqual(parsed["state"], "S")
        self.assertEqual(parsed["utime_ticks"], 17)
        self.assertEqual(parsed["stime_ticks"], 9)
        self.assertEqual(parsed["process_start_ticks"], 1234)

    def test_proc_stat_rejects_wrong_pid_and_truncated_input(self) -> None:
        with self.assertRaisesRegex(ValueError, "PID mismatch"):
            parse_proc_stat(proc_stat(42, "x"), 43)
        with self.assertRaisesRegex(ValueError, "missing fields"):
            parse_proc_stat("42 (x) S 0 1")

    def test_pid_lock_validates_compatibility_pid_and_json_identity(self) -> None:
        record = parse_pid_lock(
            '42\n{"pid":42,"start_ticks":303,"boot_id":"boot-abc"}\n',
            expected_pid=42,
        )
        self.assertEqual(record["pid"], 42)
        self.assertEqual(record["start_ticks"], 303)
        self.assertEqual(record["boot_id"], "boot-abc")

    def test_pid_lock_rejects_mismatched_or_incomplete_identity(self) -> None:
        with self.assertRaisesRegex(ValueError, "PID mismatch"):
            parse_pid_lock('41\n{"pid":42,"start_ticks":303}\n', expected_pid=42)
        with self.assertRaisesRegex(ValueError, "missing its JSON"):
            parse_pid_lock("42\n", expected_pid=42)
        with self.assertRaisesRegex(ValueError, "valid process start time"):
            parse_pid_lock('42\n{"pid":42,"start_ticks":null}\n', expected_pid=42)

    def test_status_requires_numeric_rss_and_context_switch_fields(self) -> None:
        values = parse_status(
            "VmRSS:  2048 kB\n"
            "voluntary_ctxt_switches: 12\n"
            "nonvoluntary_ctxt_switches: 3\n"
        )
        self.assertEqual(values, {
            "rss_kib": 2048,
            "voluntary_context_switches": 12,
            "nonvoluntary_context_switches": 3,
        })
        with self.assertRaisesRegex(ValueError, "missing required"):
            parse_status("VmRSS: 1 kB\n")

    def test_process_sample_reads_procfs_fixture_without_losing_counters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            proc_root = Path(temporary)
            process = proc_root / "42"
            (process / "fd").mkdir(parents=True)
            (process / "fd" / "3").touch()
            (process / "fd" / "7").touch()
            (process / "stat").write_text(proc_stat(42, "xynoos daemon", utime=10, stime=4, start=99))
            (process / "status").write_text(
                "VmRSS: 512 kB\n"
                "voluntary_ctxt_switches: 8\n"
                "nonvoluntary_ctxt_switches: 2\n"
            )
            (process / "smaps_rollup").write_text("Rss: 512 kB\nPss: 400 kB\n")

            sample = read_process_sample(42, 1.5, proc_root)

        self.assertEqual(sample["rss_kib"], 512)
        self.assertEqual(sample["pss_kib"], 400)
        self.assertEqual(sample["fd_count"], 2)
        self.assertEqual(sample["utime_ticks"], 10)
        self.assertEqual(sample["stime_ticks"], 4)
        self.assertEqual(sample["process_start_ticks"], 99)

    def test_summary_computes_cpu_and_memory_statistics(self) -> None:
        samples = [
            {"elapsed_seconds": 0.0, "rss_kib": 100, "pss_kib": 70, "fd_count": 8,
             "utime_ticks": 10, "stime_ticks": 5, "process_start_ticks": 7,
             "voluntary_context_switches": 4, "nonvoluntary_context_switches": 2},
            {"elapsed_seconds": 10.0, "rss_kib": 200, "pss_kib": 90, "fd_count": 9,
             "utime_ticks": 20, "stime_ticks": 10, "process_start_ticks": 7,
             "voluntary_context_switches": 14, "nonvoluntary_context_switches": 3},
        ]
        summary = summarize_samples(samples, requested_seconds=10, clock_ticks=100)
        self.assertEqual(summary["rss_kib"]["max"], 200)
        self.assertEqual(summary["pss_kib"]["median"], 80)
        self.assertEqual(summary["fd_count"]["growth"], 1)
        self.assertEqual(summary["cpu_seconds"], 0.15)
        self.assertEqual(summary["average_cpu_percent_one_logical_cpu"], 1.5)

    def test_csv_field_list_is_single_column_safe(self) -> None:
        row = {
            "sample_number": 1,
            "timestamp_utc": "2026-12-05T00:00:00+00:00",
            "elapsed_seconds": 0.0,
            "pid": 42,
            "state": "S",
            "process_start_ticks": 7,
            "rss_kib": 123,
            "pss_kib": 99,
            "voluntary_context_switches": 1,
            "nonvoluntary_context_switches": 2,
            "fd_count": 8,
            "utime_ticks": 10,
            "stime_ticks": 3,
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "samples.csv"
            with path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(output, fieldnames=CSV_FIELDS)
                writer.writeheader()
                writer.writerow(row)
            with path.open(newline="", encoding="utf-8") as source:
                parsed = list(csv.DictReader(source))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["elapsed_seconds"], "0.0")
        self.assertEqual(parsed[0]["state"], "S")
        self.assertEqual(parsed[0]["rss_kib"], "123")
        self.assertEqual(len(parsed[0]), len(CSV_FIELDS))


if __name__ == "__main__":
    unittest.main()
