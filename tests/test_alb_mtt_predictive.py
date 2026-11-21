"""Contract/regression tests for the independent predictive ALB-MTT engine."""
import math

from gateway.alb_mtt import ALBMTTBalancer, ALBMTTPolicy
from gateway.balancer import LoadBalancer


ONLINE = {b: {"online": True} for b in "ABC"}


def test_independent_module_preserves_fixed_baselines():
    base = LoadBalancer(list("ABC"))
    adaptive = ALBMTTBalancer(list("ABC"))
    assert adaptive.__class__ is not base.__class__
    assert "adaptive_predictive" not in base.VALID_ALGORITHMS
    assert "adaptive_predictive" in adaptive.VALID_ALGORITHMS
    adaptive.record_start("A", "heavy")
    assert base.active_conns == {b: 0 for b in "ABC"}
    assert adaptive.active_conns["A"] == 1


def test_balances_homogeneous_idle_backends():
    router = ALBMTTBalancer(list("ABC"))
    chosen = [router.select(ONLINE, workload="light") for _ in range(300)]
    assert {b: chosen.count(b) for b in "ABC"} == {b: 100 for b in "ABC"}


def test_routes_around_real_time_backlog():
    router = ALBMTTBalancer(list("ABC"))
    for _ in range(8):
        router.record_start("A", "heavy")
    for _ in range(3):
        router.record_start("B", "heavy")
    assert router.select(ONLINE, workload="heavy") == "C"


def test_learns_slow_backend_processing():
    router = ALBMTTBalancer(list("ABC"))
    for backend, cost in (("A", 0.02), ("B", 0.20), ("C", 0.025)):
        router.record_start(backend, "light")
        router.record_finish(backend, cost + 0.005, workload="light",
                             processing_time_sec=cost)
    routed = [router.select(ONLINE, workload="light") for _ in range(30)]
    assert "B" not in routed
    assert set(routed) == {"A", "C"}


def test_workload_models_do_not_leak_between_classes():
    router = ALBMTTBalancer(list("ABC"))
    for backend, kind, cost in (("A", "light", .01), ("A", "heavy", 1.0),
                                ("B", "light", .5), ("B", "heavy", .05)):
        router.record_start(backend, kind)
        router.record_finish(backend, cost, workload=kind,
                             processing_time_sec=cost)
    assert router.select(ONLINE, workload="light") == "A"
    assert router.select(ONLINE, workload="heavy") == "B"


def test_circuit_breaker_and_automatic_reentry(monkeypatch):
    import gateway.alb_mtt.balancer as balancer_module
    current = [100.0]
    monkeypatch.setattr(balancer_module.time, "monotonic", lambda: current[0])
    router = ALBMTTBalancer(["A", "B"])
    router.record_start("A", "light")
    router.record_finish("A", 0.01, workload="light", success=False)
    assert router.snapshot()["circuit_open"]["A"]
    assert all(router.select({b: {"online": True} for b in "AB"}) == "B"
               for _ in range(10))
    current[0] += 2.0
    assert not router.snapshot()["circuit_open"]["A"]
    router.record_start("A", "light")
    router.record_finish("A", 0.01, workload="light", processing_time_sec=.01)
    assert router._failure_streak["A"] == 0


def test_all_failed_or_offline_is_safe():
    router = ALBMTTBalancer(["A"])
    assert router.select({"A": {"online": False}}) == ""
    router.record_start("A", "light")
    router.record_finish("A", 0.01, success=False, workload="light")
    assert router.select({"A": {"online": True}}) == ""


def test_policy_is_immediate_and_health_sensitive():
    p = ALBMTTPolicy(sample_interval=0, weight_smoothing_alpha=1)
    p.set_enabled(True)
    assert p.current_algorithm == "adaptive_predictive"
    def snap(active, latency, online=True):
        return {"online": online, "arpb": active, "l_avg": latency,
                "cpu_ba": 15.0, "ram_usage_pct": 20.0,
                "metrics_age_s": 0.2, "totals": {"requests": 10, "failed": 0}}
    data = {"A": snap(0, 40), "B": snap(0, 40), "C": snap(0, 40)}
    p.observe(data, now=100.0)
    assert len(set(p.current_weights.values())) == 1
    data["B"] = snap(6, 480)
    p.observe(data, now=101.0)
    assert p.current_weights["B"] < p.current_weights["A"]
    data["B"] = snap(6, 480, online=False)
    p.observe(data, now=102.0)
    assert p.current_weights["B"] == 0
    p.reset()
    assert not p.enabled and p.current_weights == {}


def test_reset_drops_learning_and_transient_failure_penalties():
    router = ALBMTTBalancer(list("ABC"))
    router.record_start("B", "heavy")
    router.record_finish("B", .5, workload="heavy", processing_time_sec=.5)
    router.record_start("A", "heavy")
    router.record_finish("A", .05, success=False, workload="heavy")
    router.reset_stats()
    assert router.snapshot()["active_conns"] == {b: 0 for b in "ABC"}
    assert all(not v for v in router.snapshot()["circuit_open"].values())
    assert all(not v for v in router.snapshot()["service_time_ema_ms"].values())


def test_confirmed_health_recovery_immediately_reopens_circuit(monkeypatch):
    import gateway.alb_mtt.balancer as balancer_module
    monkeypatch.setattr(balancer_module.time, "monotonic", lambda: 10.)
    router = ALBMTTBalancer(["A", "B"])
    router.record_start("A", "medium")
    router.record_finish("A", .1, workload="medium", success=False)
    assert router.snapshot()["circuit_open"]["A"]
    router.update_telemetry({"A": {"online": False}, "B": {"online": True}})
    router.update_telemetry({"A": {"online": True, "metrics_age_s": 0},
                             "B": {"online": True, "metrics_age_s": 0}})
    assert not router.snapshot()["circuit_open"]["A"]

def test_single_half_open_probe_with_older_completions(monkeypatch):
    import gateway.alb_mtt.balancer as module
    clock = [1.]
    monkeypatch.setattr(module.time, "monotonic", lambda: clock[0])
    router = ALBMTTBalancer(["A"])
    router.record_start("A")
    router.record_start("A")
    router.record_finish("A", .1, success=False, probe=False)
    clock[0] += 2
    assert router.select(ONLINE) == "A"
    router.record_start("A")
    router.record_finish("A", .1, success=True, probe=False)
    assert router.select(ONLINE) == ""
    router.record_finish("A", .1, success=True, probe=True)
    assert router.select(ONLINE) == "A"


def test_gateway_routes_work_and_learns_from_backend_response(monkeypatch):
    import pytest
    from unittest.mock import AsyncMock
    from collections import deque
    import httpx
    import gateway.app as gateway

    async def exercise():
        router = ALBMTTBalancer(list("ABC"))
        monkeypatch.setattr(gateway, "alb_lb", router)
        monkeypatch.setattr(gateway, "policy", ALBMTTPolicy())
        monkeypatch.setattr(gateway, "server_remote_metrics", {
            b: {"online": True, "metrics": {}} for b in "ABC"})
        monkeypatch.setattr(gateway, "server_events", {b: deque() for b in "ABC"})
        monkeypatch.setattr(gateway, "server_totals", {
            b: dict(requests=0, failed=0, successful=0) for b in "ABC"})
        monkeypatch.setattr(gateway, "request_events", deque())
        monkeypatch.setattr(gateway, "policy_events", deque())
        for name in ("total_requests", "successful_requests", "failed_requests"):
            monkeypatch.setattr(gateway, name, 0)
        backend = AsyncMock()
        backend.post.return_value = httpx.Response(200, json={"processing_time_sec": .12})
        monkeypatch.setattr(gateway, "backend_client", backend)
        enabled = await gateway.set_auto_policy(gateway.PolicyRequest(enabled=True))
        assert enabled["policy_version"] == ALBMTTPolicy.POLICY_VERSION
        for kind in ("light", "medium", "heavy"):
            data = await gateway.work(gateway.WorkRequest(workload=kind))
            assert data["routing_strategy"] == "adaptive_predictive"
            assert router.snapshot()["service_time_ema_ms"][data["server_id"]][kind] == 120
        assert not any(router.active_conns.values())
        await gateway.set_auto_policy(gateway.PolicyRequest(enabled=False))
        assert gateway.active_router() is gateway.lb

    # Backend replies complete synchronously in this test (no socket or timer).
    with pytest.raises(StopIteration):
        exercise().send(None)
