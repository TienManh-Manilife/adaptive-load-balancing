import unittest

from gateway.policy import AdaptivePolicy
from gateway.balancer import LoadBalancer


class AdaptivePolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = AdaptivePolicy(
            confirmations=1,
            cooldown_seconds=0,
            sample_interval=1,
        )
        self.policy.set_enabled(True)

    def test_uniform_low_load_keeps_round_robin(self):
        backends = {
            sid: {
                "online": True,
                "metrics_age_s": 0,
                "cpu_ba": 5,
                "ram_usage_pct": 10,
                "arpb": 0,
                "l_avg": 100,
                "er": 0,
            }
            for sid in ("A", "B", "C")
        }
        self.policy.observe(backends, {"l_95": 120, "er": 0}, now=100)
        self.assertEqual(self.policy.current_algorithm, "round_robin")

    def test_imbalanced_load_selects_wrr_and_prefers_healthier_backend(self):
        backends = {
            "A": {"online": True, "metrics_age_s": 0, "cpu_ba": 90, "ram_usage_pct": 80, "arpb": 8, "l_avg": 700, "er": 6},
            "B": {"online": True, "metrics_age_s": 0, "cpu_ba": 20, "ram_usage_pct": 30, "arpb": 1, "l_avg": 100, "er": 0},
            "C": {"online": True, "metrics_age_s": 0, "cpu_ba": 50, "ram_usage_pct": 50, "arpb": 3, "l_avg": 300, "er": 1},
        }
        self.policy.observe(backends, {"l_95": 800, "er": 2}, now=100)
        self.assertEqual(self.policy.current_algorithm, "weighted_round_robin")
        self.assertGreater(self.policy.current_weights["B"], self.policy.current_weights["A"])

    def test_missing_telemetry_falls_back_to_least_connections(self):
        backends = {
            "A": {"online": True, "metrics_age_s": 0},
            "B": {"online": True, "metrics_age_s": 0},
        }
        self.policy.observe(backends, {}, now=100)
        self.assertEqual(self.policy.current_algorithm, "least_connections")

    def test_offline_backend_gets_zero_weight(self):
        backends = {
            "A": {"online": False, "metrics_age_s": 0},
            "B": {"online": True, "metrics_age_s": 0, "cpu_ba": 10, "ram_usage_pct": 20, "arpb": 0, "l_avg": 100, "er": 0},
        }
        self.policy.observe(backends, {}, now=100)
        self.assertEqual(self.policy.current_weights["A"], 0)
        self.assertGreater(self.policy.current_weights["B"], 0)

    def test_repeated_weights_do_not_reset_smooth_wrr_phase(self):
        balancer = LoadBalancer(["A", "B", "C"])
        balancer.set_weights({"A": 2, "B": 5, "C": 3})
        balancer._wrr_current["A"] = 7
        before = dict(balancer._wrr_current)
        balancer.set_weights({"A": 2, "B": 5, "C": 3})
        self.assertEqual(balancer._wrr_current, before)


if __name__ == "__main__":
    unittest.main()
