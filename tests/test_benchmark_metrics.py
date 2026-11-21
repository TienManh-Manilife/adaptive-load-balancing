"""Small deterministic regression checks for the benchmark's measured metrics."""
import math
import unittest
from pathlib import Path
from types import SimpleNamespace

from utils.parse_and_evaluate import summarize_run
from utils.run_benchmark import Runner, phases_for, parse_scenarios
from utils.score_benchmark import aggregate_windows
from utils.scoring import normalize_metric, rerank

ROOT = Path(__file__).resolve().parents[1]


class BenchmarkMetricTests(unittest.TestCase):
    def setUp(self):
        # Do not initialize Runner (would create a CSV / a network client).
        self.runner = Runner.__new__(Runner)
        self.runner.batch_id = "test-batch"
        self.runner.backend_urls = {sid: f"http://127.0.0.1:800{i}" for i, sid in enumerate("ABC", 1)}

    @staticmethod
    def events():
        events = [{"type": "phase", "name": "steady", "started_at": 120,
                   "duration": 1, "target_rps": 6}]
        events.extend({"type": "slot", "phase_sent": "steady",
                       "scheduled_at": 120.1 + i * 0.1, "sent": True}
                      for i in range(6))
        events.extend({"type": "request", "phase_sent": "steady",
                       "scheduled_at": 120.1 + i * .1,
                       "sent_at": 120.1 + i * .1,
                       "completed_at": 120.2 + i * .1,
                       "ok": True, "server_id": "A", "latency_ms": 100,
                       "processing_time_ms": 55}
                      for i in range(5))
        events.extend([{"type": "failure_started", "backend": "A", "at": 120.01},
                       {"type": "failure_restored", "backend": "A", "at": 120.05}])
        return events

    @staticmethod
    def sample():
        return [(120.5, {"backends": {sid: {"cpu_ba": 10, "ram_ba_mb": 60,
                                               "ram_usage_pct": 12, "arpb": 0}
                                       for sid in "ABC"},
                          "gateway": {"adaptation_events": [], "recovery_events": []}})]

    def test_failure_rt_is_architecture_neutral_and_requires_failed_backend(self):
        events = self.events()
        measured = Runner.measured_recovery_events(events, "A")
        self.assertEqual(len(measured), 1)
        self.assertEqual(measured[0]["stable_successes"], 5)
        self.assertAlmostEqual(measured[0]["duration_ms"], (120.6 - 120.01) * 1000)
        # Recovering another backend or incomplete evidence must not produce RT.
        self.assertEqual(Runner.measured_recovery_events(events, "B"), [])
        self.assertEqual(Runner.measured_recovery_events(events[:-1], "A"), [])
        four_successes = [e for e in events if e.get("type") != "request" or e.get("scheduled_at") != 120.1]
        self.assertEqual(Runner.measured_recovery_events(four_successes, "A"), [])

    def test_window_sla_counts_unresolved_and_imbalance_bounded(self):
        events = self.events()
        scenario = {"id": "rr_failure", "baseline": "RR", "workload": "Low",
                    "pattern": "steady", "failure_backend": "A",
                    "failure_after_seconds": 2}
        phase = {"name": "steady", "rps": 6, "target_rps": 6}
        row = self.runner.row(scenario, "basic", "RR", "run1", 1, 42,
                              1, phase, 120, 121, events, self.sample(), 0)
        self.assertEqual(row["n_sent"], 6)
        self.assertEqual(row["n_success"], 5)
        self.assertEqual(row["n_unresolved"], 1)
        self.assertEqual(row["n_sla_evaluated"], 6)
        self.assertEqual(row["n_sla_pass"], 5)
        self.assertAlmostEqual(row["sla_pass_rate_pct"], 5 / 6 * 100, places=3)
        self.assertEqual(row["sla_pass"], "false")
        self.assertEqual(row["request_imbalance_pct"], 100)
        self.assertAlmostEqual(float(row["load_imbalance_cv"]), math.sqrt(2), places=5)
        self.assertAlmostEqual(row["recovery_time_ms"], 590)
        self.assertEqual(row["adaptation_time_ms"], "N/A")
        self.assertEqual(row["system_ram_avg_pct"], 12)
        self.assertEqual(row["gateway_overhead_ms"], "N/A")

        summary = summarize_run([row], ["A", "B", "C"])
        self.assertAlmostEqual(summary["SPR_pct"], 5 / 6 * 100, places=3)
        self.assertAlmostEqual(summary["RT_ms"], 590)
        self.assertEqual(summary["Check_planned"], True)
        self.assertEqual(summary["Check_sent"], True)
        self.assertEqual(summary["Check_completed"], True)
        score = aggregate_windows([row])
        self.assertEqual(score["workload"], "Failure")
        self.assertAlmostEqual(score["recovery_time_ms"], 590)
        self.assertAlmostEqual(score["overall_request_imbalance_pct"], 100)
        self.assertEqual(normalize_metric(100, "overall_request_imbalance_pct"), 0)

    def test_ranking_uses_only_common_measured_metrics(self):
        base = {"scenario_family": "steady:steady", "workload": "Low", "target_rps": 10}
        rows = [
            {**base, "architecture_variant": "ALB-MTT", "avg_latency_ms": 50,
             "adaptation_time_ms": 100},
            {**base, "architecture_variant": "RR", "avg_latency_ms": 60},
        ]
        ranked = rerank(rows, weights={"avg_latency_ms": .5, "adaptation_time_ms": .5})
        by_variant = {r["architecture_variant"]: r for r in ranked}
        self.assertEqual(by_variant["ALB-MTT"]["composite_score"], 90.0)
        self.assertEqual(by_variant["RR"]["composite_score"], 88.0)
        self.assertEqual(by_variant["ALB-MTT"]["rank"], 1)
        self.assertEqual(by_variant["ALB-MTT"]["comparison_score_coverage_pct"], 50)
        self.assertNotEqual(by_variant["ALB-MTT"]["composite_score_all_available"],
                            by_variant["ALB-MTT"]["composite_score"])

    def test_scenario_matrix_preserved(self):
        _, scenarios = parse_scenarios(ROOT / "utils" / "scenarios.txt")
        normal = [s for s in scenarios if str(s.get("failure_injection", "false")).lower() != "true"]
        failure = [s for s in scenarios if str(s.get("failure_injection", "false")).lower() == "true"]
        self.assertEqual((len(normal), len(failure)), (40, 8))
        self.assertTrue(all(phases_for(s) for s in scenarios))

    def test_resume_rejects_count_corruption(self):
        self.runner.args = SimpleNamespace(duration=None)
        scenario = {"pattern": "steady", "rps": 6, "duration": 1}
        valid = {"phase": "steady", "sample_index": 1, "window_sec": 1,
                 "target_rps": 6, "n_sent": 5, "n_planned": 6,
                 "n_skipped": 1, "n_success": 4, "n_failed": 1,
                 "n_unresolved": 0, "n_completed": 5}
        self.assertTrue(self.runner._is_complete_run_group([valid], scenario))
        invalid = dict(valid, n_completed=6)
        self.assertFalse(self.runner._is_complete_run_group([invalid], scenario))
        invalid = dict(valid, target_rps=7)
        self.assertFalse(self.runner._is_complete_run_group([invalid], scenario))


if __name__ == "__main__":
    unittest.main()
