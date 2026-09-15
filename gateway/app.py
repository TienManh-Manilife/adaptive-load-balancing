from .balancer import LoadBalancer
import asyncio
import os
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Deque, Dict, Optional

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
load_state = {
    "running": False,
    "preset": None,
    "target_rps": 0.0,
    "duration_s": 0.0,
    "payload_size": 100,
    "started_at": None,
    "generated": 0,
}


class WorkRequest(BaseModel):
    payload_size: int = Field(default=100, ge=1, le=10000)


class ExperimentRequest(BaseModel):
    preset: Optional[str] = None
    custom_rps: Optional[float] = Field(default=None, gt=0, le=2000)
    duration_s: Optional[float] = Field(default=None, gt=0, le=3600)
    payload_size: Optional[int] = Field(default=None, ge=1, le=10000)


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

    # CPU/RAM/active values belong to Person 1's backend /metrics endpoint.
    # Several common field names are accepted to make integration easier.
    cpu = _extract_number(metrics, "cpu_percent", "cpu", "cpu_usage")
    ram = _extract_number(metrics, "ram_percent", "memory_percent", "ram", "memory_usage")
    remote_active = _extract_number(metrics, "active_requests", "active")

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
        "ram_percent": round(float(ram), 1) if ram is not None else None,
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
            "requests": total_requests,
            "successful": successful_requests,
            "failed": failed_requests,
            "uptime_s": round(now - started_at, 1),
        },
        "load": dict(load_state),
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
    success = lb.set_algorithm(name)
    if not success:
        raise HTTPException(status_code=400, detail="Invalid algorithm")
    return {"status": "success", "current_algorithm": lb.algorithm}

@app.get("/algorithm")
def get_algorithm():
    return {"current_algorithm": lb.algorithm, "stats": {"active_conns": lb.active_conns, "rt_ema": lb.response_times}}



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
            record["metrics"] = data if isinstance(data, dict) else None
        else:
            record["metrics"] = None
    except Exception:
        # /metrics is Person 1's responsibility. Backend can still be online
        # while this endpoint is not implemented yet.
        record["metrics"] = None
    record["last_updated"] = time.time()


@app.on_event("startup")
async def startup_tasks():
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

    asyncio.create_task(sampler())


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
    lb.record_start(server_id)
    _t0 = time.perf_counter()
    if server_id not in BACKENDS:
        raise HTTPException(status_code=503, detail=f"Unknown backend selected: {server_id}")

    started = time.perf_counter()
    active_requests += 1
    server_active_requests[server_id] += 1
    total_requests += 1
    server_totals[server_id]["requests"] += 1

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(f"{BACKENDS[server_id]}/work", json=body.model_dump())

        latency_ms = (time.perf_counter() - started) * 1000.0
        ok = response.status_code < 400
        event = {"at": time.time(), "latency_ms": latency_ms, "ok": ok, "server_id": server_id}
        request_events.append(event)
        server_events[server_id].append(event)

        if ok:
            successful_requests += 1
            server_totals[server_id]["successful"] += 1
            data = response.json()
            return {
                **data,
                "server_id": server_id,
                "total_latency_ms": round(latency_ms, 2),
            }

        failed_requests += 1
        server_totals[server_id]["failed"] += 1
        raise HTTPException(status_code=response.status_code, detail=response.text)

    except httpx.RequestError as exc:
        failed_requests += 1
        server_totals[server_id]["failed"] += 1
        latency_ms = (time.perf_counter() - started) * 1000.0
        event = {"at": time.time(), "latency_ms": latency_ms, "ok": False, "server_id": server_id}
        request_events.append(event)
        server_events[server_id].append(event)
        raise HTTPException(status_code=503, detail=f"Backend {server_id} unavailable: {exc}")
    finally:
        active_requests -= 1
        server_active_requests[server_id] -= 1


async def _fire_one(client: httpx.AsyncClient, payload_size: int):
    try:
        await client.post(
            f"{SELF_URL}/work",
            json={"payload_size": payload_size},
            timeout=12.0,
        )
    except Exception:
        # /work already records gateway-visible failures when possible.
        pass


def _resolve_experiment(body: ExperimentRequest) -> dict:
    if body.custom_rps is not None:
        return {
            "preset": "custom",
            "rps": float(body.custom_rps),
            "duration": float(body.duration_s or 25.0),
            "payload_size": int(body.payload_size or 100),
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
    return {"preset": preset, **config}


async def _load_runner(config: dict):
    load_state.update({
        "running": True,
        "preset": config["preset"],
        "target_rps": config["rps"],
        "duration_s": config["duration"],
        "payload_size": config["payload_size"],
        "started_at": time.time(),
        "generated": 0,
    })

    interval = 1.0 / config["rps"]
    end_at = time.perf_counter() + config["duration"]
    next_fire = time.perf_counter()
    pending = set()

    async with httpx.AsyncClient() as client:
        while time.perf_counter() < end_at and load_state["running"]:
            now = time.perf_counter()
            if now < next_fire:
                await asyncio.sleep(next_fire - now)
                continue

            task = asyncio.create_task(_fire_one(client, config["payload_size"]))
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


@app.post("/experiment/reset")
async def reset_experiment():
    global total_requests, successful_requests, failed_requests, active_requests

    await _cancel_load_task()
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

    load_state.update({
        "running": False,
        "preset": None,
        "target_rps": 0.0,
        "duration_s": 0.0,
        "payload_size": 100,
        "started_at": None,
        "generated": 0,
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