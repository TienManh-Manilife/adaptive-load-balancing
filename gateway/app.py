from .balancer import LoadBalancer
from .policy import AdaptivePolicy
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
policy = AdaptivePolicy()


# Khoi tao Load Balancer boi Toan (dat dung sau BACKENDS)
SELF_URL = os.getenv("SELF_URL", "http://127.0.0.1:8000")
DEFAULT_BACKEND = os.getenv("DEFAULT_BACKEND", "A").upper()

WINDOW_SECONDS = 10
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
    if not values:
        return 0.0
    vals = sorted(values)
    idx = int(round((len(vals) - 1) * p))
    return float(vals[max(0, min(idx, len(vals) - 1))])


def _recent(events: Deque[dict], now: Optional[float] = None):
    now = now or time.time()
    cutoff = now - WINDOW_SECONDS
    return [event for event in events if event["at"] >= cutoff]


def _event_metrics(events: Deque[dict], now: Optional[float] = None) -> dict:
    now = now or time.time()
    recent = _recent(events, now)
    latencies = [event["latency_ms"] for event in recent]
    successes = sum(1 for event in recent if event["ok"])
    errors = len(recent) - successes

    if recent:
        effective_span = min(WINDOW_SECONDS, max(1.0, now - recent[0]["at"]))
    else:
        effective_span = WINDOW_SECONDS

    return {
        "requests_in_window": len(recent), # Số request trong 10s qua
        "rps": round(len(recent) / effective_span, 2), # Số request/giây
        "throughput_rps": round(successes / effective_span, 2), # Số request thành công/giây
        "avg_latency_ms": round(statistics.fmean(latencies), 2) if latencies else 0.0, # Độ trễ trung bình (ms)
        "p50_latency_ms": round(percentile(latencies, 0.50), 2), # Độ trễ p50 (ms)
        "p95_latency_ms": round(percentile(latencies, 0.95), 2), # Độ trễ p95 (ms)
        "p99_latency_ms": round(percentile(latencies, 0.99), 2), # Độ trễ p99 (ms)
        "error_rate": round(errors / len(recent), 4) if recent else 0.0, # Tỷ lệ lỗi trong 10s qua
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

    cpu = _extract_number(metrics, "cpu_percent", "cpu", "cpu_usage")
    ram = _extract_number(metrics, "ram_percent", "memory_percent", "ram", "memory_usage")
    ram_mb = _extract_number(metrics, "ram_mb", "memory_mb")
    remote_active = _extract_number(metrics, "active_requests", "active")
    processing_ms = _extract_number(
        metrics,
        "avg_processing_time_ms",
        "processing_time_ms",
    )
    backend_request_count = _extract_number(metrics, "request_count", "requests")
    backend_error_count = _extract_number(metrics, "error_count", "errors")

    return {
        "server_id": server_id,
        "url": BACKENDS[server_id],
        "online": bool(remote.get("online")),
        "last_updated": remote.get("last_updated"),
        "health": remote.get("health"),
        "health_error": remote.get("error"),
        **observed,
        "active_requests": int(remote_active) if remote_active is not None else server_active_requests[server_id],
        "cpu_percent": round(float(cpu), 1) if cpu is not None else None,
        "ram_percent": round(float(ram), 2) if ram is not None else None,
        "ram_mb": round(float(ram_mb), 2) if ram_mb is not None else None,
        "avg_processing_time_ms": round(float(processing_ms), 2) if processing_ms is not None else None,
        "backend_request_count": int(backend_request_count) if backend_request_count is not None else None,
        "backend_error_count": int(backend_error_count) if backend_error_count is not None else None,
        "totals": dict(server_totals[server_id]),
        "backend_metrics": metrics,
    }


def metrics_snapshot(include_history: bool = True) -> Dict:
    now = time.time()
    global_metrics = _event_metrics(request_events, now)
    snapshot = {
        "timestamp": now,
        "window_seconds": WINDOW_SECONDS,
        **global_metrics,
        "active_requests": active_requests,
        "totals": {
            "requests": total_requests, # Tổng số request đã nhận
            "successful": successful_requests, # Tổng số request thành công
            "failed": failed_requests, # Tổng số request thất bại
            "uptime_s": round(now - started_at, 1), # Tổng thời gian hoạt động của gateway (s)
        },
        "load": dict(load_state),
        "routing": lb.snapshot(),
        "policy": policy.snapshot(),
        "policy_events": list(policy_events),
        "actions": {k: v for k, v in SIMULATED_SCALE.items() if k != "last_action_monotonic"},
        "action_events": list(action_events),
        "servers": {
            server_id: server_snapshot(server_id, now)
            for server_id in BACKENDS
        },
    }
    if include_history:
        snapshot["history"] = list(metric_history)
    return snapshot


# ---------------------------------------------------------------------------
# Routing integration point for Person 3
# ---------------------------------------------------------------------------
def select_backend() -> str:
    if policy.enabled:
        previous_samples = policy.decisions
        policy.observe(lb.active_conns)
        if policy.decisions != previous_samples:
            policy_events.append({"at": time.time(), **dict(policy.last_decision)})
        lb.set_algorithm(policy.current_algorithm)
    return lb.select(server_remote_metrics)


class PolicyRequest(BaseModel):
    enabled: bool


@app.post("/policy/auto")
def set_auto_policy(body: PolicyRequest):
    policy.set_enabled(body.enabled)
    if body.enabled:
        policy.current_algorithm = lb.algorithm
    return {"status": "success", **policy.snapshot(), **lb.snapshot()}


@app.get("/policy/auto")
def get_auto_policy():
    return {**policy.snapshot(), **lb.snapshot()}

@app.post("/algorithm/{name}")
def set_algorithm(name: str):
    if not lb.set_algorithm(name):
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Invalid algorithm",
                "valid": list(lb.VALID_ALGORITHMS),
            },
        )
    policy.set_enabled(False)
    policy.current_algorithm = lb.algorithm
    return {"status": "success", **lb.snapshot(), "policy": policy.snapshot()}


@app.get("/algorithm")
def get_algorithm():
    return lb.snapshot()


@app.post("/benchmark/seed/{seed}")
def set_benchmark_seed(seed: int):
    lb.set_seed(seed)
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
        "routing": lb.snapshot(),
        "scale": {k: v for k, v in SIMULATED_SCALE.items() if k != "last_action_monotonic"},
        "recent_actions": list(action_events),
    }


@app.post("/actions/execute")
def execute_action(body: ActionRequest):
    now_wall = time.time()
    if body.action == "SET_ALGORITHM":
        if not body.algorithm or not lb.set_algorithm(body.algorithm):
            raise HTTPException(status_code=400, detail={
                "message": "Invalid or missing algorithm",
                "valid": list(lb.VALID_ALGORITHMS),
            })
        policy.set_enabled(False)
        policy.current_algorithm = lb.algorithm
        outcome = {"executed": True, "algorithm": lb.algorithm}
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
        record["online"] = True
        record["error"] = None
    except Exception as exc:
        record["online"] = False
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
                metric_history.append({
                    "t": snap["timestamp"],
                    "rps": snap["rps"],
                    "throughput": snap["throughput_rps"],
                    "p95": snap["p95_latency_ms"],
                    "avg": snap["avg_latency_ms"],
                    "error_rate": snap["error_rate"],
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


@app.post("/work")
async def work(body: WorkRequest):
    global active_requests, total_requests, successful_requests, failed_requests

    server_id = select_backend()
    if server_id not in BACKENDS:
        raise HTTPException(status_code=503, detail="No healthy backend available")
    if not server_remote_metrics[server_id]["online"]:
        raise HTTPException(status_code=503, detail=f"Backend {server_id} is offline")
    selected_algorithm = lb.algorithm
    selected_strategy = lb.last_strategy
    selected_policy_action = dict(policy.last_decision)

    started = time.perf_counter()
    lb.record_start(server_id)
    active_requests += 1
    server_active_requests[server_id] += 1
    total_requests += 1
    server_totals[server_id]["requests"] += 1
    ok = False
    result = None
    try:
        client = backend_client
        if client is None:
            raise HTTPException(status_code=503, detail="Gateway client not started")
        response = await client.post(f"{BACKENDS[server_id]}/work", json=body.model_dump())
        if response.status_code >= 400:
            raise HTTPException(status_code=response.status_code, detail=response.text)
        data = response.json()
        ok = True
        result = {**data, "server_id": server_id, "routing_algorithm": selected_algorithm,
                  "routing_strategy": selected_strategy,
                  "policy_action": selected_policy_action,
                  "total_latency_ms": round((time.perf_counter() - started) * 1000, 2)}
        return result
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"Backend {server_id} unavailable: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Invalid backend response") from exc
    finally:
        elapsed = time.perf_counter() - started
        event = {"at": time.time(), "latency_ms": elapsed * 1000.0,
                 "ok": ok, "server_id": server_id,
                 "routing_algorithm": selected_algorithm,
                 "routing_strategy": selected_strategy,
                 "policy_action": selected_policy_action}
        request_events.append(event)
        server_events[server_id].append(event)
        if ok:
            successful_requests += 1
            server_totals[server_id]["successful"] += 1
        else:
            failed_requests += 1
            server_totals[server_id]["failed"] += 1
        lb.record_finish(server_id, elapsed)
        active_requests = max(0, active_requests - 1)
        server_active_requests[server_id] = max(0, server_active_requests[server_id] - 1)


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
async def reset_experiment():
    global total_requests, successful_requests, failed_requests, active_requests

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
    policy.set_enabled(False)
    policy.current_algorithm = "round_robin"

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