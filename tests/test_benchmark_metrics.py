"""Focused regression tests for benchmark metric accounting.

Run from the project root with: python -m unittest discover -s tests -v
"""
import time
import unittest

from utils.run_benchmark import Runner
from utils.parse_and_evaluate import SKIPPED_RE


class BenchmarkMetricTests(unittest.TestCase):
    def setUp(self):
        self.runner = Runner.__new__(Runner)
        self.runner.batch_id = "unit-test"
        self.start = time.time()
        self.scenario = {
            "id": "unit", "workload": "light", "pattern": "steady",
            "baseline": "RR", "sla_p95_limit_ms": 300,
            "sla_error_limit_pct": 1,
        }
        self.phase = {"name": "steady", "target_rps": 2}

    def test_request_count_identities_and_sla(self):
        t = self.start
        events = [
            {"type": "slot", "phase_sent": "steady", "scheduled_at": t + .1, "sent": True},
            {"type": "slot", "phase_sent": "steady", "scheduled_at": t + .6, "sent": True},
            {"type": "slot", "phase_sent": "steady", "scheduled_at": t + .9, "sent": False},
            {"type": "request", "phase_sent": "steady", "scheduled_at": t + .1,
             "sent_at": t + .1, "completed_at": t + .12, "latency_ms": 20,
             "ok": True, "server_id": "A", "processing_time_ms": 2.5},
            {"type": "request", "phase_sent": "steady", "scheduled_at": t + .6,
             "sent_at": t + .6, "completed_at": t + .7, "latency_ms": 100,
             "ok": False, "server_id": "B", "processing_time_ms": None},
        ]
        samples = [
            (t + .2, {sid: {"cpu_ba": 10, "ram_ba_mb": 50, "arpb": 0} for sid in "ABC"}),
            (t + .8, {sid: {"cpu_ba": 20, "ram_ba_mb": 55, "arpb": 1} for sid in "ABC"}),
        ]
        row = self.runner.row(self.scenario, "basic", "RR", "run", 1, 1, 1,
                              self.phase, t, t + 1, events, samples, 1)
        self.assertEqual(row["n_planned"], 3)
        self.assertEqual(row["n_sent"], 2)
        self.assertEqual(row["n_skipped"], 1)
        self.assertEqual(row["n_planned"], row["n_sent"] + row["n_skipped"])
        self.assertEqual(row["n_success"], 1)
        self.assertEqual(row["n_failed"], 1)
        self.assertEqual(row["n_unresolved"], 0)
        self.assertEqual(row["n_sent"], row["n_success"] + row["n_failed"] + row["n_unresolved"])
        self.assertEqual(row["n_completed"], row["n_success"] + row["n_failed"])
        self.assertEqual(row["n_sla_evaluated"], 2)
        self.assertEqual(row["n_sla_pass"], 1)
        self.assertEqual(row["sla_pass_rate_pct"], 50.0)
        self.assertEqual(row["server_a_request_share_pct"], 50.0)
        self.assertEqual(row["server_b_request_share_pct"], 50.0)
        self.assertEqual(row["server_a_avg_processing_ms"], 2.5)

    def test_unresolved_sent_request_is_not_dropped(self):
        t = self.start
        events = [
            {"type": "slot", "phase_sent": "steady", "scheduled_at": t + .1, "sent": True},
        ]
        samples = [(t + .2, {sid: {} for sid in "ABC"})]
        row = self.runner.row(self.scenario, "basic", "RR", "run", 1, 1, 1,
                              self.phase, t, t + 1, events, samples, 0)
        self.assertEqual(row["n_sent"], 1)
        self.assertEqual(row["n_completed"], 0)
        self.assertEqual(row["n_unresolved"], 1)
        self.assertEqual(row["unresolved_rate_pct"], 100.0)
        self.assertEqual(row["n_sla_evaluated"], 0)
        self.assertEqual(row["n_sla_pass"], 0)
        self.assertEqual(row["sla_pass_rate_pct"], "N/A")

    def test_late_completion_stays_in_its_scheduled_window(self):
        t = self.start
        events = [
            {"type": "slot", "phase_sent": "steady", "scheduled_at": t + .1, "sent": True},
            {"type": "request", "phase_sent": "steady", "scheduled_at": t + .1,
             "sent_at": t + .1, "completed_at": t + 2.0, "latency_ms": 1900,
             "ok": True, "server_id": "C", "processing_time_ms": 1900},
        ]
        samples = [(t + .2, {sid: {} for sid in "ABC"})]
        row = self.runner.row(self.scenario, "basic", "RR", "run", 1, 1, 1,
                              self.phase, t, t + 1, events, samples, 0)
        self.assertEqual(row["n_sent"], 1)
        self.assertEqual(row["n_completed"], 1)
        self.assertEqual(row["n_unresolved"], 0)
        self.assertEqual(row["n_sla_evaluated"], 1)
        self.assertEqual(row["n_sla_pass"], 0)

    def test_parser_accepts_skipped_note_written_by_runner(self):
        self.assertEqual(SKIPPED_RE.search("generator_skipped_slots=7").group(1), "7")
        self.assertEqual(SKIPPED_RE.search("generator_skipped_total_for_run=8").group(1), "8")


if __name__ == "__main__":
    unittest.main()
