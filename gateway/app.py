from .balancer import LoadBalancer
from .alb_mtt import ALBMTTBalancer, ALBMTTPolicy
import asyncio
import os
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Deque, Dict, Optional, Literal

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Distributed Cloud Performance Gateway")

# ---------------------------------------------------------------------------
# Backend integration contract
# ---------------------------------------------------------------------------
# Person 1 can run three servers on these addresses (or override with env vars).
# Expected backend API:
#   GET  /health
#   POST /work
#   GET  /metrics    (CPU/RAM/active requests/etc.; optional while integrating)

# Khoi tao Load Balancer boi Toan
BACKENDS = {
    "A": os.getenv("BACKEND_A_URL", "http://127.0.0.1:8001"),
    "B": os.getenv("BACKEND_B_URL", "http://127.0.0.1:8002"),
    "C": os.getenv("BACKEND_C_URL", "http://127.0.0.1:8003"),
}

# khoi tao bo dieu phoi load balancer
lb = LoadBalancer(list(BACKENDS.keys()))
alb_lb = ALBMTTBalancer(list(BACKENDS.keys()))
policy = ALBMTTPolicy()

# External proxy modes forward to the actual Nginx/HAProxy service.
# Local launcher uses published ports; Compose uses service DNS names.
PROXY_URLS = {
    "nginx": os.getenv("NGINX_URL", "http://127.0.0.1:8080").rstrip("/"),
    "haproxy": os.getenv("HAPROXY_URL", "http://127.0.0.1:8081").rstrip("/"),
}
external_proxy: Optional[str] = None
ROUTING_CHOICES = (*LoadBalancer.VALID_ALGORITHMS, "alb_mtt", *PROXY_URLS)


def routing_snapshot() -> dict:
    snapshot = active_router().snapshot()
    selected = external_proxy or ("alb_mtt" if policy.enabled else lb.algorithm)
    if external_proxy:
        snapshot.update(current_algorithm=external_proxy,
                        last_routing_strategy=external_proxy,
                        active_conns=None, response_time_ema_ms=None)
    return {**snapshot, "selection": selected,
            "available_algorithms": list(ROUTING_CHOICES),
            "fixed_algorithm": lb.algorithm,
            "proxy_url": PROXY_URLS.get(external_proxy),
            "fixed_wrr_weights": lb.get_weights()}


def active_router():
    """Use an isolated routing state for ALB-MTT; preserve fixed baselines."""
    return alb_lb if policy.enabled else lb


# Khoi tao Load Balancer boi Toan (dat dung sau BACKENDS)
SELF_URL = os.getenv("SELF_URL", "http://127.0.0.1:8000")
DEFAULT_BACKEND = os.getenv("DEFAULT_BACKEND", "A").upper()

WINDOW_SECONDS = 10
SLA_LATENCY_MS = float(os.getenv("SLA_LATENCY_MS", "500"))
MAX_EVENTS = 20_000
HISTORY_POINTS = 120

started_at = time.time()
request_events: Deque[dict] = deque(maxlen=MAX_EVENTS)
server_events: Dict[str, Deque[dict]] = {
    server_id: deque(maxlen=MAX_EVENTS) for server_id in BACKENDS
}
metric_history: Deque[dict] = deque(maxlen=HISTORY_POINTS)
policy_events: Deque[dict] = deque(maxlen=1000)
action_events: Deque[dict] = deque(maxlen=1000)
SIMULATED_SCALE = {
    "mode": "simulation_only",
    "configured_backends": len(BACKENDS),
    "desired_instances": len(BACKENDS),
    "minimum_instances": 1,
    "maximum_instances": len(BACKENDS) + 3,
    "cooldown_seconds": 30,
    "last_action_monotonic": 0.0,
}

active_requests = 0
total_requests = 0
successful_requests = 0
failed_requests = 0
server_active_requests = {server_id: 0 for server_id in BACKENDS}
server_totals = {
    server_id: {"requests": 0, "successful": 0, "failed": 0}
    for server_id in BACKENDS
}
server_remote_metrics: Dict[str, dict] = {
    server_id: {
        "online": False,
        "health": None,
        "metrics": None,
        "last_updated": None,
        "error": "Not checked yet",
    }
    for server_id in BACKENDS
}

load_task: Optional[asyncio.Task] = None
backend_client: Optional[httpx.AsyncClient] = None
load_state = {
    "running": False,
    "preset": None,
    "target_rps": 0.0,      # Mục tiêu RPS
    "duration_s": 0.0,      # Thời gian chạy thử nghiệm (s)
    "payload_size": 100,    # Kích thước payload (byte)
    "workload": "light",    # Loại workload: light, medium, heavy
    "started_at": None,     # Thời gian bắt đầu thử nghiệm (timestamp)
    "generated": 0,         # Số lượng request đã được tạo ra
    "client_completed": 0,  # Số lượng request đã hoàn thành bởi client
    "client_failed": 0,     # Số lượng request thất bại bởi client
}


adaptation_state = {
    "change_at": None, "phase": None, "stable_signature": None,
    "stable_samples": 0, "decision_count_at_start": 0,
    "at_events": [], "failure_at": None,
    "failed_backend": None, "recovery_started_at": None,
    "recovery_stable_samples": 0, "rt_events": [],
}


class WorkRequest(BaseModel):
    payload_size: int = Field(default=100, ge=1, le=10000)
    workload: Literal["light", "medium", "heavy"] = "light"


class ExperimentRequest(BaseModel):
    preset: Optional[str] = None
    custom_rps: Optional[float] = Field(default=None, gt=0, le=2000)
    duration_s: Optional[float] = Field(default=None, gt=0, le=3600)
    payload_size: Optional[int] = Field(default=None, ge=1, le=10000)
    workload: Literal["light", "medium", "heavy"] = "light"


LOAD_PRESETS = {
    "low": {"rps": 1.0, "duration": 25.0, "payload_size": 100},
    "medium": {"rps": 5.0, "duration": 25.0, "payload_size": 150},
    "high": {"rps": 15.0, "duration": 25.0, "payload_size": 200},
    "burst": {"rps": 40.0, "duration": 12.0, "payload_size": 250},
}


def percentile(values, p: float) -> float:
    """Nearest-rank percentile, returned in the same unit as values."""
    if not values:
        return 0.0
    vals = sorted(values)
    rank = max(1, int(__import__("math").ceil(p * len(vals))))
    return float(vals[min(rank - 1, len(vals) - 1)])


def _event_metrics(events: Deque[dict], now: Optional[float] = None) -> dict:
    """Experiment-wide metrics; latency statistics use successful requests only."""
    now = now or time.time()
    samples = list(events)
    successful = [event for event in samples if event.get("ok") is True]
    latencies = [float(event["latency_ms"]) for event in successful]
    errors = sum(1 for event in samples if event.get("ok") is not True)
    if load_state.get("started_at") is not None and load_state.get("duration_s", 0) > 0:
        span = min(float(load_state["duration_s"]), max(1.0, now - float(load_state["started_at"])))
    elif samples:
        span = max(1.0, now - float(samples[0]["at"]))
    else:
        span = 1.0
    evaluated = len(samples)
    sla_pass = sum(1 for event in successful if float(event["latency_ms"]) <= SLA_LATENCY_MS)
    return {
        "requests_evaluated": evaluated,
        "tp": round(len(successful) / span, 3),
        "l_avg": round(statistics.fmean(latencies), 2) if latencies else None,
        "l_95": round(percentile(latencies, 0.95), 2) if latencies else None,
        "l_99": round(percentile(latencies, 0.99), 2) if latencies else None,
        "er": round(errors / evaluated * 100.0, 3) if evaluated else 0.0,
        "spr": round(sla_pass / evaluated * 100.0, 3) if evaluated else 0.0,
    }


def _extract_number(data: Optional[dict], *keys):
    if not isinstance(data, dict):
        return None
    for key in keys:
        value = data.get(key)
        if isinstance(value, (int, float)):
            return value
    return None


def server_snapshot(server_id: str, now: Optional[float] = None) -> dict:
    now = now or time.time()
    observed = _event_metrics(server_events[server_id], now)
    remote = server_remote_metrics[server_id]
    metrics = remote.get("metrics") if isinstance(remote.get("metrics"), dict) else {}

    cpu = _extract_number(metrics, "cpu_ba", "cpu_percent", "cpu", "cpu_usage")
    ram_mb = _extract_number(metrics, "ram_ba_mb", "ram_mb", "memory_mb")
    remote_active = _extract_number(metrics, "arpb", "active_requests", "active")

    routed_total = sum(item["requests"] for item in server_totals.values())
    routed = server_totals[server_id]["requests"]
    active_value = int(remote_active) if remote_active is not None else server_active_requests[server_id]
    return {
        "server_id": server_id,
        "url": BACKENDS[server_id],
        "online": bool(remote.get("online")),
        "last_updated": remote.get("last_updated"),
        "health": remote.get("health"),
        "health_error": remote.get("error"),
        **observed,
        "rspb": round(routed / routed_total * 100.0, 2) if routed_total else 0.0,
        "arpb": active_value,
        "active_requests": active_value,
        "cpu_ba": round(float(cpu), 1) if cpu is not None else None,
        "ram_ba": round(float(ram_mb), 2) if ram_mb is not None else None,
        "ram_limit_mb": _extract_number(metrics, "ram_limit_mb"),
        "ram_usage_pct": _extract_number(metrics, "ram_usage_pct"),
        "metrics_age_s": (
            round(max(0.0, now - float(remote["last_updated"])), 3)
            if remote.get("last_updated") is not None else None
        ),
        "totals": dict(server_totals[server_id]),
        "backend_metrics": metrics,
    }


def metrics_snapshot(include_history: bool = True) -> Dict:
    now = time.time()
    global_metrics = _event_metrics(request_events, now)
    n_success = successful_requests
    n_failed = failed_requests
    n_completed = n_success + n_failed
    n_unresolved = max(0, active_requests)
    n_sent = total_requests
    n_planned = int(round(load_state.get("target_rps", 0.0) * load_state.get("duration_s", 0.0)))
    n_generated = int(load_state.get("generated", 0))
    n_skipped = (
        max(0, n_planned - n_generated)
        if load_state.get("preset") and not load_state.get("running")
        else 0
    )
    # The selected backend is unknown until an external proxy responds.
    # For proxy mode, use sampled backend gauges rather than Python-router counts.
    if external_proxy:
        active_values = [server_snapshot(sid, now)["arpb"] for sid in BACKENDS
                         if server_remote_metrics[sid]["online"] and
                         _extract_number(server_remote_metrics[sid].get("metrics") or {},
                                         "arpb", "active_requests", "active") is not None]
        if len(active_values) != len(BACKENDS):
            active_values = []
    else:
        active_values = [server_active_requests[sid] for sid in BACKENDS]
    mean_active = statistics.fmean(active_values) if active_values else 0.0
    li = (statistics.pstdev(active_values) / mean_active) if mean_active > 0 else None
    snapshot = {
        "timestamp": now,
        "sla_latency_ms": SLA_LATENCY_MS,
        **global_metrics,
        "li": round(li, 4) if li is not None else None,
        "at_seconds": (adaptation_state["at_events"][-1]["duration_ms"] / 1000.0
                       if adaptation_state["at_events"] else None),
        "rt_seconds": (adaptation_state["rt_events"][-1]["duration_ms"] / 1000.0
                       if adaptation_state["rt_events"] else None),
        "adaptation_events": list(adaptation_state["at_events"]),
        "recovery_events": list(adaptation_state["rt_events"]),
        "active_requests": active_requests,
        "totals": {
            "n_sent": n_sent, "n_success": n_success, "n_failed": n_failed,
            "n_completed": n_completed, "n_unresolved": n_unresolved,
            "n_skipped": n_skipped, "requests": n_sent,
            "successful": n_success, "failed": n_failed,
            "uptime_s": round(now - started_at, 1),
        },
        "load": dict(load_state),
        "routing": routing_snapshot(),
        "policy": policy.snapshot(),
        "policy_events": list(policy_events),
        "actions": {k: v for k, v in SIMULATED_SCALE.items() if k != "last_action_monotonic"},
        "action_events": list(action_events),
        "servers": {server_id: server_snapshot(server_id, now) for server_id in BACKENDS},
    }
    if include_history:
        snapshot["history"] = list(metric_history)
    return snapshot


# Routing integration point for Person 3
# ---------------------------------------------------------------------------
def _apply_policy_decision(backend_metrics=None) -> None:
    """Evaluate the latest sampled telemetry and apply its routing controls."""
    if not policy.enabled:
        return
    previous_samples = policy.decisions
    if backend_metrics is None:
        backend_metrics = {sid: server_snapshot(sid) for sid in BACKENDS}
    # Use recent completions for routing feedback. Dashboard metrics describe
    # the entire experiment and would carry old overload into the recovery phase.
    cutoff = time.time() - WINDOW_SECONDS
    recent_metrics = {}
    for sid, snapshot in backend_metrics.items():
        latencies = []
        failures = count = 0
        for event in reversed(server_events[sid]):
            if event["at"] < cutoff:
                break
            count += 1
            if event["ok"]:
                latencies.append(event["latency_ms"])
            else:
                failures += 1
        recent_metrics[sid] = {**snapshot,
                               "l_avg": statistics.fmean(latencies) if latencies else None,
                               "er": 100 * failures / count if count else None}
    alb_lb.update_telemetry(backend_metrics)
    policy.observe(recent_metrics)
    if policy.decisions == previous_samples:
        return

    decision = dict(policy.last_decision)
    policy_events.append({"at": time.time(), **decision})
    if decision.get("weights"):
        alb_lb.set_weights(decision["weights"])
    if policy.current_algorithm in alb_lb.VALID_ALGORITHMS:
        alb_lb.set_algorithm(policy.current_algorithm)


def _update_adaptation_stability() -> None:
    started = adaptation_state.get("change_at")
    if started is None or not policy.enabled:
        return
    if policy.decisions <= adaptation_state.get("decision_count_at_start", 0):
        return
    signature = (policy.current_algorithm, tuple(sorted(alb_lb.get_weights().items())))
    if signature == adaptation_state.get("stable_signature"):
        adaptation_state["stable_samples"] += 1
    else:
        adaptation_state["stable_signature"] = signature
        adaptation_state["stable_samples"] = 1
    if adaptation_state["stable_samples"] >= 3:
        completed = time.time()
        adaptation_state["at_events"].append({
            "phase": adaptation_state.get("phase"), "started_at": started,
            "completed_at": completed, "duration_ms": round((completed-started)*1000, 3),
            "algorithm": policy.current_algorithm, "weights": alb_lb.get_weights(),
            "stable_samples": adaptation_state["stable_samples"],
        })
        del adaptation_state["at_events"][:-100]
        adaptation_state["change_at"] = None
        adaptation_state["phase"] = None
        adaptation_state["stable_signature"] = None
        adaptation_state["stable_samples"] = 0


def _update_recovery_stability() -> None:
    failure_started_at = adaptation_state.get("failure_at")
    recovery_started_at = adaptation_state.get("recovery_started_at")
    backend_id = adaptation_state.get("failed_backend")
    if failure_started_at is None or recovery_started_at is None or backend_id is None:
        return
    backend = server_remote_metrics.get(backend_id, {})
    now = time.time()
    if now - float(recovery_started_at) > 30.0:
        # Do not let an uncompleted benchmark recovery be completed by unrelated
        # traffic much later.
        adaptation_state["failed_backend"] = None
        adaptation_state["failure_at"] = None
        adaptation_state["recovery_started_at"] = None
        adaptation_state["recovery_stable_samples"] = 0
        return
    fresh = (backend.get("last_updated") is not None
             and now - float(backend["last_updated"]) <= 3.0
             and isinstance(backend.get("metrics"), dict))
    if not backend.get("online") or not fresh:
        return

    # System recovery is confirmed only after five consecutive successful
    # Gateway requests completed after the failed backend became healthy again.
    after_restore = sorted(
        (e for e in request_events
         if float(e.get("at", 0)) >= float(recovery_started_at)),
        key=lambda e: float(e.get("at", 0)),
    )
    streak = 0
    stable_at = None
    for event in after_restore:
        if event.get("ok") is True:
            streak += 1
            if streak == 5:
                stable_at = float(event["at"])
                break
        else:
            streak = 0
    if stable_at is None:
        return

    adaptation_state["rt_events"].append({
        "backend": backend_id, "started_at": failure_started_at,
        "recovery_started_at": recovery_started_at, "completed_at": stable_at,
        "duration_ms": round((stable_at-float(failure_started_at))*1000, 3),
        "stable_successes": 5,
    })
    del adaptation_state["rt_events"][:-100]
    adaptation_state["failed_backend"] = None
    adaptation_state["failure_at"] = None
    adaptation_state["recovery_started_at"] = None
    adaptation_state["recovery_stable_samples"] = 0


class PhaseTransitionRequest(BaseModel):
    phase: str
    started_at: float


@app.post("/benchmark/phase-transition")
def benchmark_phase_transition(body: PhaseTransitionRequest):
    if not policy.enabled:
        return {"tracked": False, "reason": "adaptive policy is disabled"}
    adaptation_state.update({
        "change_at": float(body.started_at), "phase": body.phase,
        "stable_signature": None, "stable_samples": 0,
        "decision_count_at_start": policy.decisions,
    })
    return {"tracked": True, "phase": body.phase, "started_at": body.started_at}


def select_backend(workload="light", router=None) -> str:
    # Policy decisions are refreshed by the 1-second sampler, not per request.
    router = router if router is not None else active_router()
    if router is alb_lb:
        return router.select(server_remote_metrics, workload)
    return router.select(server_remote_metrics)


class PolicyRequest(BaseModel):
    enabled: bool


def enable_adaptive() -> None:
    global external_proxy
    external_proxy = None
    policy.set_enabled(True)
    alb_lb.set_algorithm(policy.current_algorithm)
    _apply_policy_decision()


async def switch_routing(name: str) -> dict:
    global external_proxy
    name = lb._normalize_algorithm(name)
    name = {"adaptive_predictive": "alb_mtt", "rr": "round_robin",
            "r": "random", "lc": "least_connections",
            "lrt": "least_response_time", "wrr": "weighted_round_robin",
            "hybrid_rr_lc": "hybrid_rr_lcs"}.get(name, name)
    if name not in ROUTING_CHOICES:
        raise HTTPException(status_code=400, detail={
            "message": "Invalid algorithm", "valid": list(ROUTING_CHOICES)})
    if name == "alb_mtt":
        if not policy.enabled:
            enable_adaptive()
    elif name in PROXY_URLS:
        # Validate reachability without changing the current routing on failure.
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(PROXY_URLS[name] + "/health")
                response.raise_for_status()
                if response.json().get("server_id") not in BACKENDS:
                    raise ValueError("Proxy health response must identify backend A, B or C")
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise HTTPException(status_code=503, detail=f"{name} unavailable at {PROXY_URLS[name]}: {exc}") from exc
        policy.set_enabled(False)
        policy.current_algorithm = lb.algorithm
        external_proxy = name
    else:
        lb.set_algorithm(name)
        external_proxy = None
        policy.set_enabled(False)
        policy.current_algorithm = lb.algorithm
    return routing_snapshot()


@app.post("/policy/auto")
async def set_auto_policy(body: PolicyRequest):
    if body.enabled:
        enable_adaptive()
    else:
        policy.set_enabled(False)
        policy.current_algorithm = lb.algorithm
    return {"status": "success", **policy.snapshot(), **routing_snapshot()}


@app.get("/policy/auto")
def get_auto_policy():
    return {**policy.snapshot(), **routing_snapshot()}


@app.post("/algorithm/{name}")
async def set_algorithm(name: str):
    return {"status": "success", **await switch_routing(name), "policy": policy.snapshot()}


@app.get("/algorithm")
def get_algorithm():
    return routing_snapshot()


@app.post("/benchmark/seed/{seed}")
def set_benchmark_seed(seed: int):
    lb.set_seed(seed)
    alb_lb.set_seed(seed)
    return {"seed": seed, "ok": True}


@app.post("/weights")
def set_weights(weights: Dict[str, int]):
    """Cập nhật trọng số Weighted Round Robin.

    Body JSON: {"A": 5, "B": 3, "C": 2}
    Weight = 0 loại backend khỏi phân phối.
    """
    previous_weights = lb.get_weights()
    has_positive = lb.set_weights(weights)
    if not has_positive:
        lb.set_weights(previous_weights)
        raise HTTPException(
            status_code=400,
            detail="Tất cả weight = 0. Cần ít nhất một backend có weight > 0.",
        )
    return {"status": "success", "weights": lb.get_weights(), **lb.snapshot()}


@app.get("/weights")
def get_weights():
    return {"weights": lb.get_weights(), **lb.snapshot()}


class ActionRequest(BaseModel):
    action: Literal["SET_ALGORITHM", "SET_WEIGHTS", "SCALE_OUT", "SCALE_IN"]
    algorithm: Optional[str] = None
    weights: Optional[Dict[str, int]] = None
    count: int = Field(default=1, ge=1, le=3)


@app.get("/actions")
def get_action_state():
    return {
        "supported_actions": ["SET_ALGORITHM", "SET_WEIGHTS", "SCALE_OUT", "SCALE_IN"],
        "weights": lb.get_weights(),
        "routing": routing_snapshot(),
        "scale": {k: v for k, v in SIMULATED_SCALE.items() if k != "last_action_monotonic"},
        "recent_actions": list(action_events),
    }


@app.post("/actions/execute")
async def execute_action(body: ActionRequest):
    now_wall = time.time()
    if body.action == "SET_ALGORITHM":
        if not body.algorithm:
            raise HTTPException(status_code=400, detail="algorithm is required")
        result = await switch_routing(body.algorithm)
        outcome = {"executed": True, "algorithm": result["current_algorithm"],
                   "selection": result["selection"]}
    elif body.action == "SET_WEIGHTS":
        if body.weights is None:
            raise HTTPException(status_code=400, detail="weights is required")
        old_weights = lb.get_weights()
        if not lb.set_weights(body.weights):
            lb.set_weights(old_weights)
            raise HTTPException(status_code=400, detail="At least one backend weight must be positive")
        outcome = {"executed": True, "weights": lb.get_weights()}
    else:
        now_mono = time.monotonic()
        elapsed = now_mono - SIMULATED_SCALE["last_action_monotonic"]
        if elapsed < SIMULATED_SCALE["cooldown_seconds"]:
            raise HTTPException(status_code=429, detail={
                "message": "Scale action is in cooldown",
                "retry_after_seconds": round(SIMULATED_SCALE["cooldown_seconds"] - elapsed, 2),
            })
        delta = body.count if body.action == "SCALE_OUT" else -body.count
        desired = SIMULATED_SCALE["desired_instances"] + delta
        if desired < SIMULATED_SCALE["minimum_instances"] or desired > SIMULATED_SCALE["maximum_instances"]:
            raise HTTPException(status_code=400, detail={
                "message": "Requested simulated capacity is outside configured bounds",
                "minimum_instances": SIMULATED_SCALE["minimum_instances"],
                "maximum_instances": SIMULATED_SCALE["maximum_instances"],
            })
        previous = SIMULATED_SCALE["desired_instances"]
        SIMULATED_SCALE["desired_instances"] = desired
        SIMULATED_SCALE["last_action_monotonic"] = now_mono
        outcome = {
            "executed": False,
            "simulated": True,
            "reason": "No backend lifecycle manager is configured; routing capacity is unchanged",
            "previous_desired_instances": previous,
            "desired_instances": desired,
        }
    event = {"at": now_wall, "action": body.action, **outcome}
    action_events.append(event)
    return {"status": "success", **event}


async def _poll_backend(server_id: str, client: httpx.AsyncClient):
    base_url = BACKENDS[server_id]
    record = server_remote_metrics[server_id]
    try:
        health_response = await client.get(f"{base_url}/health", timeout=1.5)
        health_response.raise_for_status()
        record["health"] = health_response.json()
        was_online = bool(record.get("online"))
        record["online"] = True
        record["error"] = None
        if not was_online and adaptation_state.get("failure_at") is not None:
            adaptation_state["recovery_started_at"] = time.time()
            adaptation_state["recovery_stable_samples"] = 0
    except Exception as exc:
        was_online = bool(record.get("online"))
        record["online"] = False
        if was_online:
            adaptation_state["failure_at"] = time.time()
            adaptation_state["failed_backend"] = server_id
            adaptation_state["recovery_started_at"] = None
            adaptation_state["recovery_stable_samples"] = 0
        record["health"] = None
        record["metrics"] = None
        record["error"] = str(exc)
        record["last_updated"] = time.time()
        return

    try:
        metrics_response = await client.get(f"{base_url}/metrics", timeout=1.5)
        if metrics_response.status_code < 400:
            data = metrics_response.json()
            if isinstance(data, dict):
                # Accept both the new flat contract and the previous nested
                # {"metrics": {...}} shape during integration.
                nested = data.get("metrics")
                record["metrics"] = nested if isinstance(nested, dict) else data
            else:
                record["metrics"] = None
        else:
            record["metrics"] = None
    except Exception:
        # /metrics is Person 1's responsibility. Backend can still be online
        # while this endpoint is not implemented yet.
        record["metrics"] = None
    record["last_updated"] = time.time()


@app.on_event("startup")
async def startup_tasks():
    global backend_client
    backend_client = httpx.AsyncClient(timeout=httpx.Timeout(15.0), limits=httpx.Limits(max_connections=500, max_keepalive_connections=100))

    async def sampler():
        async with httpx.AsyncClient() as client:
            while True:
                await asyncio.gather(
                    *(_poll_backend(server_id, client) for server_id in BACKENDS),
                    return_exceptions=True,
                )
                snap = metrics_snapshot(include_history=False)
                _apply_policy_decision(snap["servers"])
                _update_adaptation_stability()
                _update_recovery_stability()
                metric_history.append({
                    "t": snap["timestamp"],
                    "throughput": snap["tp"],
                    "p95": snap["l_95"] or 0,
                    "avg": snap["l_avg"] or 0,
                    "er": snap["er"],
                })
                await asyncio.sleep(1)

    app.state.sampler_task = asyncio.create_task(sampler())


@app.on_event("shutdown")
async def close_clients():
    await _cancel_load_task()
    task = getattr(app.state, "sampler_task", None)
    if task is not None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    if backend_client is not None:
        await backend_client.aclose()


@app.get("/", response_class=HTMLResponse)
def home():
    path = Path(__file__).resolve().parent / "static" / "index.html"
    return HTMLResponse(path.read_text(encoding="utf-8"))


@app.get("/health")
def health():
    return {"status": "ok", "gateway": "distributed-performance-gateway", "port": 8000}


@app.get("/metrics-json")
def metrics_json():
    return metrics_snapshot(include_history=True)


@app.get("/benchmark/metrics")
def benchmark_metrics():
    """Compact telemetry endpoint for benchmark sampling (without long history)."""
    return metrics_snapshot(include_history=False)


@app.post("/work")
async def work(body: WorkRequest):
    global active_requests, total_requests, successful_requests, failed_requests

    started = time.perf_counter()
    total_requests += 1
    active_requests += 1
    server_id = None
    ok = False
    router = active_router()
    proxy_mode = external_proxy
    selected_algorithm = proxy_mode or router.algorithm
    selected_strategy = proxy_mode or router.last_strategy
    selected_policy_action = dict(policy.last_decision)
    lb_started = False
    processing_time = None
    probe = False
    failure_kind = "congestion"
    dispatched_at = started
    try:
        if proxy_mode:
            client = backend_client
            if client is None:
                raise HTTPException(status_code=503, detail="Gateway client not started")
            response = await client.post(PROXY_URLS[proxy_mode] + "/work", json=body.model_dump())
            # Only attribute a response to a backend when it provides a valid ID.
            if response.status_code >= 400:
                server_id = response.headers.get("X-Backend-ID")
                if server_id in BACKENDS:
                    server_totals[server_id]["requests"] += 1
                else:
                    server_id = None
                raise HTTPException(status_code=response.status_code, detail=response.text,
                                    headers={"X-Backend-ID": server_id} if server_id else None)
            data = response.json()
            if not isinstance(data, dict) or data.get("server_id") not in BACKENDS:
                raise HTTPException(status_code=502, detail="Invalid proxy backend identity")
            server_id = data["server_id"]
            server_totals[server_id]["requests"] += 1
            ok = True
            return {**data, "routing_algorithm": selected_algorithm,
                    "routing_strategy": selected_strategy, "policy_action": selected_policy_action,
                    "total_latency_ms": round((time.perf_counter() - started) * 1000, 2)}
        if router is alb_lb:
            try:
                server_id = await router.wait_select(server_remote_metrics, body.workload)
            except TimeoutError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        else:
            server_id = select_backend(body.workload, router)
        if server_id not in BACKENDS or not server_remote_metrics[server_id]["online"]:
            raise HTTPException(status_code=503, detail="No healthy backend available")
        selected_algorithm = router.algorithm
        selected_strategy = router.last_strategy
        selected_policy_action = dict(policy.last_decision)
        if router is alb_lb:
            router.record_start(server_id, body.workload)
            probe = router.is_recovery_probe(server_id)
        else:
            router.record_start(server_id)
        lb_started = True
        dispatched_at = time.perf_counter()
        server_active_requests[server_id] += 1
        server_totals[server_id]["requests"] += 1

        client = backend_client
        if client is None:
            raise HTTPException(status_code=503, detail="Gateway client not started")
        response = await client.post(f"{BACKENDS[server_id]}/work", json=body.model_dump())
        if response.status_code >= 400:
            failure_kind = ("congestion" if response.status_code in (408, 429, 504)
                            else "application" if response.status_code < 500 else "backend")
            raise HTTPException(status_code=response.status_code, detail=response.text, headers={"X-Backend-ID": server_id})
        data = response.json()
        processing_time = data.get("processing_time_sec")
        ok = True
        return {
            **data,
            "server_id": server_id,
            "routing_algorithm": selected_algorithm,
            "routing_strategy": selected_strategy,
            "policy_action": selected_policy_action,
            "total_latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }
    except httpx.RequestError as exc:
        failure_kind = ("congestion" if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout, httpx.PoolTimeout))
                        else "backend")
        raise HTTPException(status_code=503, detail=f"Backend unavailable: {exc}", headers={"X-Backend-ID": server_id} if server_id in BACKENDS else None) from exc
    except ValueError as exc:
        failure_kind = "backend"
        raise HTTPException(status_code=502, detail="Invalid backend response", headers={"X-Backend-ID": server_id} if server_id in BACKENDS else None) from exc
    finally:
        elapsed = time.perf_counter() - started
        event = {
            "at": time.time(),
            "latency_ms": elapsed * 1000.0,
            "ok": ok,
            "server_id": server_id,
            "routing_algorithm": selected_algorithm,
            "routing_strategy": selected_strategy,
            "policy_action": selected_policy_action,
        }
        request_events.append(event)
        if server_id in server_events:
            server_events[server_id].append(event)
        if ok:
            successful_requests += 1
            if server_id in server_totals:
                server_totals[server_id]["successful"] += 1
        else:
            failed_requests += 1
            if server_id in server_totals:
                server_totals[server_id]["failed"] += 1
        if lb_started:
            if router is alb_lb:
                router.record_finish(server_id, time.perf_counter() - dispatched_at, workload=body.workload,
                                     processing_time_sec=processing_time, success=ok, probe=probe,
                                     failure_kind=failure_kind)
            else:
                router.record_finish(server_id, elapsed)
            server_active_requests[server_id] = max(0, server_active_requests[server_id] - 1)
        active_requests = max(0, active_requests - 1)


async def _fire_one(client: httpx.AsyncClient, payload_size: int, workload: str):
    try:
        response = await client.post(
            f"{SELF_URL}/work",
            json={"payload_size": payload_size, "workload": workload},
            timeout=18.0,
        )
        load_state["client_completed"] += 1
        if response.status_code >= 400:
            load_state["client_failed"] += 1
    except Exception:
        load_state["client_completed"] += 1
        load_state["client_failed"] += 1


def _resolve_experiment(body: ExperimentRequest) -> dict:
    if body.custom_rps is not None:
        return {
            "preset": "custom",
            "rps": float(body.custom_rps),
            "duration": float(body.duration_s or 25.0),
            "payload_size": int(body.payload_size or 100),
            "workload": body.workload,
        }

    preset = (body.preset or "").lower()
    if preset not in LOAD_PRESETS:
        raise HTTPException(
            status_code=400,
            detail=f"preset must be one of {list(LOAD_PRESETS)} or provide custom_rps",
        )
    config = dict(LOAD_PRESETS[preset])
    if body.duration_s is not None:
        config["duration"] = float(body.duration_s)
    if body.payload_size is not None:
        config["payload_size"] = int(body.payload_size)
    return {"preset": preset, **config, "workload": body.workload}


async def _load_runner(config: dict):
    load_state.update({
        "running": True,
        "preset": config["preset"],
        "target_rps": config["rps"],
        "duration_s": config["duration"],
        "payload_size": config["payload_size"],
        "workload": config["workload"],
        "started_at": time.time(),
        "generated": 0,
        "client_completed": 0,
        "client_failed": 0,
    })

    interval = 1.0 / config["rps"]
    end_at = time.perf_counter() + config["duration"]
    next_fire = time.perf_counter()
    pending = set()

    try:
        async with httpx.AsyncClient() as client:
            while time.perf_counter() < end_at and load_state["running"]:
                now = time.perf_counter()
                if now < next_fire:
                    await asyncio.sleep(next_fire - now)
                    continue

                task = asyncio.create_task(
                    _fire_one(client, config["payload_size"], config["workload"])
                )
                pending.add(task)
                task.add_done_callback(pending.discard)
                load_state["generated"] += 1
                next_fire += interval

                # If the event loop falls far behind, do not create an unbounded burst
                # attempting to "catch up" every missed scheduling slot.
                if next_fire < time.perf_counter() - 1.0:
                    next_fire = time.perf_counter()

            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
    except asyncio.CancelledError:
        for task in list(pending):
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        raise
    finally:
        load_state["running"] = False


async def _cancel_load_task():
    global load_task
    load_state["running"] = False
    if load_task and not load_task.done():
        load_task.cancel()
        try:
            await load_task
        except BaseException:
            pass
    load_task = None


@app.post("/experiment/start")
async def start_experiment(body: ExperimentRequest):
    global load_task
    config = _resolve_experiment(body)
    await _cancel_load_task()
    if policy.enabled:
        adaptation_state["change_at"] = time.time()
        adaptation_state["last_at"] = None
    load_task = asyncio.create_task(_load_runner(config))
    return {"started": True, **config}


@app.post("/experiment/stop")
async def stop_experiment():
    await _cancel_load_task()
    return {"stopped": True}


async def _reset_backend_counters():
    async with httpx.AsyncClient(timeout=5.0) as client:
        responses = await asyncio.gather(
            *(client.post(f"{url}/reset") for url in BACKENDS.values()),
            return_exceptions=True,
        )
    failures = [str(r) if isinstance(r, Exception) else str(r.status_code)
                for r in responses if isinstance(r, Exception) or r.status_code != 200]
    if failures:
        raise HTTPException(status_code=503, detail=f"Backend reset failure: {failures}")


@app.post("/experiment/reset")
async def reset_experiment(preserve_routing: bool = False):
    global total_requests, successful_requests, failed_requests, active_requests
    restore_adaptive = preserve_routing and policy.enabled
    restore_weights = lb.get_weights() if preserve_routing else None

    await _cancel_load_task()
    # Wait for the outgoing /work handlers to settle, never erase in-flight counters.
    deadline = time.perf_counter() + 20.0
    while active_requests > 0 and time.perf_counter() < deadline:
        await asyncio.sleep(0.05)
    if active_requests > 0:
        raise HTTPException(status_code=409, detail="Requests still active; cannot safely reset")
    await _reset_backend_counters()
    # Refresh remote snapshots immediately; never report stale pre-reset backend totals.
    async with httpx.AsyncClient() as refresh_client:
        await asyncio.gather(*(_poll_backend(sid, refresh_client) for sid in BACKENDS))
    if not all(server_remote_metrics[sid]["online"] for sid in BACKENDS):
        raise HTTPException(status_code=503, detail="Backend became unavailable during reset")
    request_events.clear()
    metric_history.clear()
    policy_events.clear()
    action_events.clear()
    SIMULATED_SCALE["desired_instances"] = SIMULATED_SCALE["configured_backends"]
    SIMULATED_SCALE["last_action_monotonic"] = 0.0
    for events in server_events.values():
        events.clear()

    total_requests = 0
    successful_requests = 0
    failed_requests = 0
    active_requests = 0
    for server_id in BACKENDS:
        server_active_requests[server_id] = 0
        server_totals[server_id] = {"requests": 0, "successful": 0, "failed": 0}
    lb.reset_stats()
    alb_lb.reset_stats()
    # Every benchmark repetition starts with equal WRR weights so a previous
    # ALB-MTT run cannot leak its learned distribution into another baseline.
    lb.set_weights({server_id: 1 for server_id in BACKENDS})
    alb_lb.set_weights({server_id: 1 for server_id in BACKENDS})
    adaptation_state.update({
        "change_at": None, "phase": None, "stable_signature": None,
        "stable_samples": 0, "decision_count_at_start": 0,
        "at_events": [], "failure_at": None,
        "failed_backend": None, "recovery_started_at": None,
        "recovery_stable_samples": 0, "rt_events": [],
    })
    policy.reset()
    if restore_weights is not None:
        lb.set_weights(restore_weights)
    if restore_adaptive:
        enable_adaptive()

    load_state.update({
        "running": False,
        "preset": None,
        "target_rps": 0.0,
        "duration_s": 0.0,
        "payload_size": 100,
        "workload": "light",
        "started_at": None,
        "generated": 0,
        "client_completed": 0,
        "client_failed": 0,
    })
    return {"reset": True}


# Backward-compatible aliases for the previous UI/scripts.
@app.post("/load/start")
async def legacy_start_load(body: ExperimentRequest):
    return await start_experiment(body)


@app.post("/load/stop")
async def legacy_stop_load():
    return await stop_experiment()


@app.post("/reset")
async def legacy_reset():
    return await reset_experiment()
