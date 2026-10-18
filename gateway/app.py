from .balancer import LoadBalancer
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
    "target_rps": 0.0,
    "duration_s": 0.0,
    "payload_size": 100,
    "workload": "light",
    "started_at": None,
    "generated": 0,
    "client_completed": 0,
    "client_failed": 0,
}

ai_auto_state = {
    "enabled": False,
    "target_p95_ms": 120.0,
    "strategy": "cost_latency_balance",
    "last_action": "Heterogeneous cloud baseline (A: 2GiB, B: 4GiB, C: 8GiB)",
    "last_action_time": None,
    "actions_count": 0,
}
ai_scaling_log: Deque[dict] = deque(maxlen=50)


class ServerTuneConfig(BaseModel):
    allocated_ram_gib: Optional[float] = None
    allocated_cpu_cores: Optional[float] = None
    intensity_pct: Optional[float] = None


class AITuneRequest(BaseModel):
    server_id: Optional[str] = None
    allocated_ram_gib: Optional[float] = None
    allocated_cpu_cores: Optional[float] = None
    intensity_pct: Optional[float] = None
    servers: Optional[Dict[str, ServerTuneConfig]] = None


class AIAutoModeRequest(BaseModel):
    enabled: bool = True
    target_p95_ms: Optional[float] = 120.0
    strategy: Optional[str] = "cost_latency_balance"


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
        "requests_in_window": len(recent),
        "rps": round(len(recent) / effective_span, 2),
        "throughput_rps": round(successes / effective_span, 2),
        "avg_latency_ms": round(statistics.fmean(latencies), 2) if latencies else 0.0,
        "p50_latency_ms": round(percentile(latencies, 0.50), 2),
        "p95_latency_ms": round(percentile(latencies, 0.95), 2),
        "p99_latency_ms": round(percentile(latencies, 0.99), 2),
        "error_rate": round(errors / len(recent), 4) if recent else 0.0,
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

    cloud_limits = metrics.get("cloud_limits") or {
        "max_ram_gib": 2.0 if server_id == "A" else (4.0 if server_id == "B" else 8.0),
        "max_cpu_cores": 1.0 if server_id == "A" else (2.0 if server_id == "B" else 4.0),
        "max_storage_gib": 10.0 if server_id == "A" else (20.0 if server_id == "B" else 40.0),
    }
    ai_allocation = metrics.get("ai_allocation") or {
        "allocated_ram_gib": round(cloud_limits["max_ram_gib"] * 0.5, 2),
        "allocated_cpu_cores": round(cloud_limits["max_cpu_cores"] * 0.5, 2),
        "intensity_pct": 50.0,
        "speedup_factor": 1.0,
    }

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
        "cloud_limits": cloud_limits,
        "ai_allocation": ai_allocation,
        "totals": dict(server_totals[server_id]),
        "backend_metrics": metrics,
    }


def metrics_snapshot(include_history: bool = True) -> Dict:
    now = time.time()
    global_metrics = _event_metrics(request_events, now)
    total_allocated_ram = round(sum(
        (server_remote_metrics.get(s, {}).get("metrics") or {}).get("ai_allocation", {}).get("allocated_ram_gib", 1.0)
        for s in BACKENDS
    ), 2)

    snapshot = {
        "timestamp": now,
        "window_seconds": WINDOW_SECONDS,
        **global_metrics,
        "active_requests": active_requests,
        "totals": {
            "requests": total_requests,
            "successful": successful_requests,
            "failed": failed_requests,
            "uptime_s": round(now - started_at, 1),
        },
        "load": dict(load_state),
        "routing": lb.snapshot(),
        "ai_orchestrator": {
            "auto_scaling_enabled": ai_auto_state["enabled"],
            "target_p95_ms": ai_auto_state["target_p95_ms"],
            "strategy": ai_auto_state["strategy"],
            "last_action": ai_auto_state["last_action"],
            "last_action_time": ai_auto_state["last_action_time"],
            "actions_count": ai_auto_state["actions_count"],
            "total_allocated_ram_gib": total_allocated_ram,
            "scaling_log": list(ai_scaling_log),
        },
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
    return lb.select(server_remote_metrics)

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
    return {"status": "success", **lb.snapshot()}


@app.get("/algorithm")
def get_algorithm():
    return lb.snapshot()


@app.post("/benchmark/seed/{seed}")
def set_benchmark_seed(seed: int):
    lb.set_seed(seed)
    return {"seed": seed, "ok": True}


@app.get("/api/ai/state")
def get_ai_state():
    return {
        "auto_scaler": dict(ai_auto_state),
        "scaling_log": list(ai_scaling_log),
        "routing": lb.snapshot(),
        "servers": {server_id: server_snapshot(server_id) for server_id in BACKENDS},
    }


@app.post("/api/ai/tune")
async def ai_tune_resource(req: AITuneRequest):
    """AI control endpoint to dynamically adjust server resource within [0.0, MAX]."""
    results = {}
    async with httpx.AsyncClient(timeout=4.0) as client:
        if req.servers:
            for s_id, conf in req.servers.items():
                if s_id in BACKENDS:
                    body = conf.model_dump(exclude_none=True)
                    try:
                        resp = await client.post(f"{BACKENDS[s_id]}/resource/tune", json=body)
                        results[s_id] = resp.json()
                    except Exception as exc:
                        results[s_id] = {"error": str(exc)}
        elif req.server_id and req.server_id in BACKENDS:
            body = req.model_dump(exclude_none=True)
            body.pop("server_id", None)
            body.pop("servers", None)
            try:
                resp = await client.post(f"{BACKENDS[req.server_id]}/resource/tune", json=body)
                results[req.server_id] = resp.json()
            except Exception as exc:
                results[req.server_id] = {"error": str(exc)}
        else:
            raise HTTPException(status_code=400, detail="Must provide server_id or servers map")

    summary_str = f"Tuned servers: {list(results.keys())}"
    ai_auto_state["last_action"] = summary_str
    ai_auto_state["last_action_time"] = time.time()
    ai_auto_state["actions_count"] += 1
    ai_scaling_log.append({
        "at": time.time(),
        "type": "tune",
        "details": results,
    })
    return {"status": "success", "results": results}


@app.post("/api/ai/auto-mode")
async def toggle_ai_auto_mode(req: AIAutoModeRequest):
    ai_auto_state["enabled"] = req.enabled
    if req.target_p95_ms:
        ai_auto_state["target_p95_ms"] = req.target_p95_ms
    if req.strategy:
        ai_auto_state["strategy"] = req.strategy

    status_str = f"AI Auto Scaling {'ENABLED' if req.enabled else 'DISABLED'}"
    ai_auto_state["last_action"] = status_str
    ai_auto_state["last_action_time"] = time.time()
    ai_scaling_log.append({
        "at": time.time(),
        "type": "mode_change",
        "enabled": req.enabled,
        "details": status_str,
    })
    return {"status": "success", "auto_scaler": dict(ai_auto_state)}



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

    async def ai_scaler():
        async with httpx.AsyncClient(timeout=4.0) as client:
            last_tier = None
            while True:
                await asyncio.sleep(2.0)
                if not ai_auto_state["enabled"]:
                    continue

                snap = metrics_snapshot(include_history=False)
                rps = snap["rps"]
                p95 = snap["p95_latency_ms"]

                if rps >= 12.0 or p95 >= 100.0:
                    tier = "peak"
                    allocations = {
                        "A": {"allocated_ram_gib": 2.0, "allocated_cpu_cores": 1.0},
                        "B": {"allocated_ram_gib": 3.5, "allocated_cpu_cores": 1.8},
                        "C": {"allocated_ram_gib": 8.0, "allocated_cpu_cores": 4.0},
                    }
                    action_summary = "High load detected: Server C scaled to 8GiB RAM (4 cores), B to 3.5GiB, A to 2GiB"
                elif rps >= 3.0:
                    tier = "medium"
                    allocations = {
                        "A": {"allocated_ram_gib": 1.0, "allocated_cpu_cores": 0.5},
                        "B": {"allocated_ram_gib": 2.0, "allocated_cpu_cores": 1.0},
                        "C": {"allocated_ram_gib": 4.0, "allocated_cpu_cores": 2.0},
                    }
                    action_summary = "Medium load: Server C scaled to 4GiB RAM, B to 2GiB, A to 1GiB"
                else:
                    tier = "eco"
                    allocations = {
                        "A": {"allocated_ram_gib": 0.5, "allocated_cpu_cores": 0.25},
                        "B": {"allocated_ram_gib": 1.0, "allocated_cpu_cores": 0.5},
                        "C": {"allocated_ram_gib": 1.5, "allocated_cpu_cores": 0.75},
                    }
                    action_summary = "Low load: Server C scaled down to 1.5GiB, B to 1GiB, A to 0.5GiB (Eco mode)"

                if tier != last_tier:
                    last_tier = tier
                    ai_auto_state["last_action"] = action_summary
                    ai_auto_state["last_action_time"] = time.time()
                    ai_auto_state["actions_count"] += 1
                    ai_scaling_log.append({
                        "at": time.time(),
                        "type": "auto_scale",
                        "tier": tier,
                        "rps": rps,
                        "p95": p95,
                        "action": action_summary,
                        "allocations": allocations,
                    })
                    for sid, conf in allocations.items():
                        if sid in BACKENDS:
                            try:
                                await client.post(f"{BACKENDS[sid]}/resource/tune", json=conf)
                            except Exception:
                                pass

    app.state.sampler_task = asyncio.create_task(sampler())
    app.state.ai_scaler_task = asyncio.create_task(ai_scaler())


@app.on_event("shutdown")
async def close_clients():
    await _cancel_load_task()
    for task_name in ("sampler_task", "ai_scaler_task"):
        task = getattr(app.state, task_name, None)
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
        result = {**data, "server_id": server_id, "routing_algorithm": lb.algorithm,
                  "total_latency_ms": round((time.perf_counter() - started) * 1000, 2)}
        return result
    except httpx.RequestError as exc:
        raise HTTPException(status_code=503, detail=f"Backend {server_id} unavailable: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="Invalid backend response") from exc
    finally:
        elapsed = time.perf_counter() - started
        event = {"at": time.time(), "latency_ms": elapsed * 1000.0,
                 "ok": ok, "server_id": server_id}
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