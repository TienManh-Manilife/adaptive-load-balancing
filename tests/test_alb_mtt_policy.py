"""Unit tests for ALB-MTT Adaptive Policy (gateway/policy.py).

Tests decision branches, boundary thresholds, anti-flapping (confirmations & cooldown),
latency disparity detection, metric degradation, missing/invalid telemetry, and backward-compatibility.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest
from gateway.policy import ALBMTTPolicy, AdaptivePolicy


def test_initial_state_and_disabled():
    policy = ALBMTTPolicy()
    assert not policy.enabled
    assert policy.current_algorithm == "round_robin"
    snap = policy.snapshot()
    assert snap["policy_name"] == "ALB-MTT"
    assert snap["version"] == "1.0"
    assert snap["enabled"] is False
    assert snap["current_algorithm"] == "round_robin"

    # Observe when disabled returns snapshot without altering algorithm
    active = {"A": 10, "B": 0, "C": 0}
    res = policy.observe(active, now=1.0)
    assert res["enabled"] is False
    assert policy.current_algorithm == "round_robin"


def test_enable_disable_toggle():
    policy = ALBMTTPolicy()
    policy.set_enabled(True)
    assert policy.enabled is True
    assert policy.last_decision["action"] == "enabled"

    policy.set_enabled(False)
    assert policy.enabled is False
    assert policy.last_decision["action"] == "disabled"


def test_normal_balanced_load_keeps_round_robin():
    policy = ALBMTTPolicy(spread_threshold=2, confirmations=3, sample_interval=0.1)
    policy.set_enabled(True)

    # 3 backends with identical load and low latency
    active = {"A": 1, "B": 1, "C": 1}
    rts = {"A": 0.010, "B": 0.012, "C": 0.011}

    for t in [1.0, 1.2, 1.4]:
        policy.observe(active, rts, now=t)
        assert policy.current_algorithm == "round_robin"
        assert policy.last_decision["action"] == "keep"


def test_concurrency_imbalance_triggers_least_connections():
    policy = ALBMTTPolicy(
        spread_threshold=2,
        confirmations=3,
        cooldown_seconds=5.0,
        sample_interval=0.1,
    )
    policy.set_enabled(True)

    # Spread = 4 - 0 = 4 >= spread_threshold (2)
    imbalanced_active = {"A": 4, "B": 1, "C": 0}
    normal_rts = {"A": 0.010, "B": 0.010, "C": 0.010}

    # Sample 1: Confirming 1/3
    policy.observe(imbalanced_active, normal_rts, now=1.0)
    assert policy.current_algorithm == "round_robin"
    assert policy.last_decision["action"] == "confirming"
    assert policy.last_decision["candidate"] == "least_connections"
    assert policy.last_decision["confirmations"] == 1

    # Sample 2: Confirming 2/3
    policy.observe(imbalanced_active, normal_rts, now=1.2)
    assert policy.current_algorithm == "round_robin"
    assert policy.last_decision["action"] == "confirming"
    assert policy.last_decision["confirmations"] == 2

    # Sample 3: Switch to least_connections!
    policy.observe(imbalanced_active, normal_rts, now=1.4)
    assert policy.current_algorithm == "least_connections"
    assert policy.last_decision["action"] == "switch"
    assert policy.last_decision["from"] == "round_robin"
    assert policy.last_decision["to"] == "least_connections"
    assert policy.last_decision["adaptation_time_ms"] == pytest.approx(400.0, rel=1e-2)


def test_cooldown_prevents_flapping():
    policy = ALBMTTPolicy(
        spread_threshold=2,
        confirmations=2,
        cooldown_seconds=10.0,
        sample_interval=0.1,
    )
    policy.set_enabled(True)

    imbalanced = {"A": 5, "B": 0, "C": 0}
    normal_rts = {"A": 0.01, "B": 0.01, "C": 0.01}

    # Switch to LC at t=1.2
    policy.observe(imbalanced, normal_rts, now=1.0)
    policy.observe(imbalanced, normal_rts, now=1.2)
    assert policy.current_algorithm == "least_connections"
    assert policy.last_decision["action"] == "switch"

    # Immediately balance the load at t=2.0 (cooldown is 10s, so until t=11.2)
    balanced = {"A": 1, "B": 1, "C": 1}
    policy.observe(balanced, normal_rts, now=2.0)
    assert policy.current_algorithm == "least_connections"  # Held in place!
    assert policy.last_decision["action"] == "hold"
    assert "cooldown" in policy.last_decision["reason"]

    # After cooldown expires at t=11.5
    policy.observe(balanced, normal_rts, now=11.5)
    assert policy.last_decision["action"] == "confirming"
    assert policy.last_decision["candidate"] == "round_robin"

    # Second confirmation triggers switch back
    policy.observe(balanced, normal_rts, now=11.7)
    assert policy.current_algorithm == "round_robin"
    assert policy.last_decision["action"] == "switch"


def test_latency_disparity_switches_to_least_response_time():
    policy = ALBMTTPolicy(
        spread_threshold=3,
        latency_disparity_ratio=2.0,
        confirmations=2,
        cooldown_seconds=5.0,
        sample_interval=0.1,
    )
    policy.set_enabled(True)

    # Active connections are balanced, but Server C has 5x higher response time
    balanced_active = {"A": 1, "B": 1, "C": 1}
    degraded_rts = {"A": 0.015, "B": 0.015, "C": 0.075}  # 75ms vs 15ms -> ratio = 5.0 >= 2.0

    policy.observe(balanced_active, degraded_rts, now=1.0)
    assert policy.last_decision["action"] == "confirming"
    assert policy.last_decision["candidate"] == "least_response_time"

    policy.observe(balanced_active, degraded_rts, now=1.2)
    assert policy.current_algorithm == "least_response_time"
    assert policy.last_decision["action"] == "switch"
    assert "latency disparity ratio" in policy.last_decision["reason"]


def test_high_systemic_latency_switches_to_least_response_time():
    policy = ALBMTTPolicy(
        latency_high_threshold_ms=50.0,
        confirmations=2,
        sample_interval=0.1,
    )
    policy.set_enabled(True)

    # All backends are slow (avg latency = 70ms >= 50ms)
    balanced_active = {"A": 1, "B": 1, "C": 1}
    slow_rts = {"A": 0.070, "B": 0.070, "C": 0.070}

    policy.observe(balanced_active, slow_rts, now=1.0)
    policy.observe(balanced_active, slow_rts, now=1.2)
    assert policy.current_algorithm == "least_response_time"
    assert policy.last_decision["action"] == "switch"
    assert "avg latency EMA" in policy.last_decision["reason"]


def test_boundary_threshold_spread():
    policy = ALBMTTPolicy(spread_threshold=3, confirmations=1, sample_interval=0.0)
    policy.set_enabled(True)

    # Spread = 2 < 3 -> should stay round_robin
    active_below = {"A": 3, "B": 1, "C": 2}
    policy.observe(active_below, now=1.0)
    assert policy.current_algorithm == "round_robin"

    # Spread = 3 >= 3 -> should switch to least_connections
    active_at_boundary = {"A": 4, "B": 1, "C": 2}
    policy.observe(active_at_boundary, now=1.1)
    assert policy.current_algorithm == "least_connections"


def test_missing_and_invalid_metrics_safety():
    policy = ALBMTTPolicy(confirmations=1, sample_interval=0.0)
    policy.set_enabled(True)

    # Fewer than 2 backends in active dict -> no crash, returns current
    policy.observe({"A": 1}, now=1.0)
    assert policy.current_algorithm == "round_robin"

    # response_times is None -> evaluates only active spread without crash
    policy.observe({"A": 5, "B": 0}, response_times=None, now=1.1)
    assert policy.current_algorithm == "least_connections"

    # response_times with None values and negative values -> filtered safely
    dirty_rts = {"A": None, "B": -0.05, "C": 0.0}
    policy.observe({"A": 1, "B": 1, "C": 1}, response_times=dirty_rts, now=12.0)
    # No valid latency disparity found -> stays/reverts based on active
    assert policy.current_algorithm in ALBMTTPolicy.SUPPORTED_ALGORITHMS


def test_sample_interval_throttling():
    policy = ALBMTTPolicy(sample_interval=1.0, confirmations=1)
    policy.set_enabled(True)

    active_imbalance = {"A": 5, "B": 0}
    policy.observe(active_imbalance, now=10.0)
    decisions_count = policy.decisions

    # Call again at t=10.2 (< 1.0s elapsed) -> throttled, decisions count unchanged
    policy.observe(active_imbalance, now=10.2)
    assert policy.decisions == decisions_count


def test_backward_compatibility_alias():
    # AdaptivePolicy is an alias of ALBMTTPolicy
    assert AdaptivePolicy is ALBMTTPolicy
    legacy_instance = AdaptivePolicy(spread_threshold=2, confirmations=2, sample_interval=0.1)
    legacy_instance.set_enabled(True)
    # Legacy caller passes only active dict
    legacy_instance.observe({"A": 4, "B": 1, "C": 0}, now=1.0)
    legacy_instance.observe({"A": 4, "B": 1, "C": 0}, now=1.2)
    assert legacy_instance.current_algorithm == "least_connections"
