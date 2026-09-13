import asyncio
import os
import statistics
import time
from collections import deque
from pathlib import Path
from typing import Deque, Dict, Optional

import httpx
import psutil
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

app = FastAPI(title="Adaptive Cloud Performance Lab")

SERVERLESS_URL = os.getenv("SERVERLESS_URL", "http://127.0.0.1:8001")
CONTAINER_URL = os.getenv("CONTAINER_URL", "http://127.0.0.1:8002")
SELF_URL = os.getenv("SELF_URL", "http://127.0.0.1:8000")
WINDOW_SECONDS = 10
MAX_EVENTS = 10_000
HISTORY_POINTS = 120

current_mode = "serverless"
auto_adapt = False
started_at = time.time()

request_events: Deque[dict] = deque(maxlen=MAX_EVENTS)
mode_history: Deque[dict] = deque(maxlen=200)
mode_history.append({"at": time.time(), "mode": current_mode, "reason": "startup"})
last_mode_change_at = time.time()
metric_history: Deque[dict] = deque(maxlen=HISTORY_POINTS)

active_requests = 0
total_requests = 0
successful_requests = 0
failed_requests = 0

load_task: Optional[asyncio.Task] = None
load_state = {
    "running": False,
    "preset": None,
    "target_rps": 0,
    "duration_s": 0,
    "started_at": None,
    "generated": 0,
}


class WorkRequest(BaseModel):
    payload_size: int = Field(default=100, ge=1, le=10000)


class ModeRequest(BaseModel):
    mode: str
    reason: str = "manual-ui"


class AutoRequest(BaseModel):
    enabled: bool


class LoadRequest(BaseModel):
    preset: str


LOAD_PRESETS = {
    "low": {"rps": 1, "duration": 25, "payload_size": 100},
    "medium": {"rps": 5, "duration": 25, "payload_size": 150},
    "high": {"rps": 15, "duration": 25, "payload_size": 200},
    "burst": {"rps": 40, "duration": 12, "payload_size": 250},
}


def percentile(values, p: float) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    idx = int(round((len(vals) - 1) * p))
    return float(vals[max(0, min(idx, len(vals) - 1))])


def recent_events(now=None):
    now = now or time.time()
    cutoff = now - WINDOW_SECONDS
    return [e for e in request_events if e["at"] >= cutoff]


def metrics_snapshot(include_history=True) -> Dict:
    now = time.time()
    recent = recent_events(now)
    latencies = [e["latency_ms"] for e in recent]
    backend_times = [e["backend_ms"] for e in recent]
    success_recent = sum(1 for e in recent if e["ok"])
    errors_recent = len(recent) - success_recent

    # During the first seconds of a test, use the observed span; after that use the full rolling window.
    if recent:
        effective_span = min(WINDOW_SECONDS, max(1.0, now - recent[0]["at"]))
    else:
        effective_span = WINDOW_SECONDS
    rps = len(recent) / effective_span
    throughput = success_recent / effective_span

    process = psutil.Process(os.getpid())
    cpu = psutil.cpu_percent(interval=None)
    memory = psutil.virtual_memory()
    process_mem_mb = process.memory_info().rss / (1024 * 1024)

    avg = statistics.fmean(latencies) if latencies else 0.0
    backend_avg = statistics.fmean(backend_times) if backend_times else 0.0
    overhead_avg = max(0.0, avg - backend_avg)

    snapshot = {
        "timestamp": now,
        "current_mode": current_mode,
        "auto_adapt": auto_adapt,
        "window_seconds": WINDOW_SECONDS,
        "requests_in_window": len(recent),
        "rps": round(rps, 2),
        "throughput_rps": round(throughput, 2),
        "active_requests": active_requests,
        "avg_latency_ms": round(avg, 2),
        "p50_latency_ms": round(percentile(latencies, 0.50), 2),
        "p95_latency_ms": round(percentile(latencies, 0.95), 2),
        "p99_latency_ms": round(percentile(latencies, 0.99), 2),
        "min_latency_ms": round(min(latencies), 2) if latencies else 0.0,
        "max_latency_ms": round(max(latencies), 2) if latencies else 0.0,
        "avg_backend_process_ms": round(backend_avg, 2),
        "avg_gateway_overhead_ms": round(overhead_avg, 2),
        "error_rate": round(errors_recent / len(recent), 4) if recent else 0.0,
        "system": {
            "cpu_percent": round(cpu, 1),
            "memory_percent": round(memory.percent, 1),
            "memory_used_gb": round((memory.total - memory.available) / (1024 ** 3), 2),
            "memory_total_gb": round(memory.total / (1024 ** 3), 2),
            "gateway_process_memory_mb": round(process_mem_mb, 1),
        },
        "totals": {
            "requests": total_requests,
            "successful": successful_requests,
            "failed": failed_requests,
            "uptime_s": round(now - started_at, 1),
        },
        "load": dict(load_state),
        "mode_history": list(mode_history)[-10:],
    }
    if include_history:
        snapshot["history"] = list(metric_history)
    return snapshot


async def change_mode(mode: str, reason: str):
    global current_mode, last_mode_change_at
    if mode not in {"serverless", "container"}:
        raise ValueError("Unsupported mode")
    if mode != current_mode:
        current_mode = mode
        last_mode_change_at = time.time()
        mode_history.append({"at": last_mode_change_at, "mode": mode, "reason": reason})


def backend_url():
    return SERVERLESS_URL if current_mode == "serverless" else CONTAINER_URL


async def maybe_auto_adapt():
    if not auto_adapt:
        return
    m = metrics_snapshot(include_history=False)
    if time.time() - last_mode_change_at < 8:
        return
    # Basic local policy for proving adaptation. It can later be replaced by ML/RL.
    high_load = m["rps"] >= 5.0
    stressed = m["rps"] >= 2.0 and m["p95_latency_ms"] >= 180
    if current_mode == "serverless" and (high_load or stressed):
        await change_mode("container", "auto: high load/latency")
    elif current_mode == "container" and m["rps"] <= 1.2 and m["active_requests"] == 0:
        await change_mode("serverless", "auto: low load")


@app.on_event("startup")
async def startup_tasks():
    async def sampler():
        while True:
            await maybe_auto_adapt()
            snap = metrics_snapshot(include_history=False)
            metric_history.append({
                "t": snap["timestamp"],
                "rps": snap["rps"],
                "p95": snap["p95_latency_ms"],
                "avg": snap["avg_latency_ms"],
                "cpu": snap["system"]["cpu_percent"],
                "active": snap["active_requests"],
                "mode": snap["current_mode"],
            })
            await asyncio.sleep(1)
    asyncio.create_task(sampler())


@app.get("/", response_class=HTMLResponse)
def home():
    path = Path(__file__).resolve().parent / "static" / "index.html"
    return HTMLResponse(path.read_text(encoding="utf-8"))


@app.get("/health")
def health():
    return {"status": "ok", "mode": current_mode}


@app.get("/metrics-json")
def metrics_json():
    return metrics_snapshot(include_history=True)


@app.post("/mode")
async def set_mode(body: ModeRequest):
    if body.mode not in {"serverless", "container"}:
        raise HTTPException(status_code=400, detail="mode must be serverless or container")
    await change_mode(body.mode, body.reason)
    return {"mode": current_mode}


@app.post("/auto")
async def set_auto(body: AutoRequest):
    global auto_adapt
    auto_adapt = body.enabled
    return {"auto_adapt": auto_adapt}


@app.post("/work")
async def work(body: WorkRequest):
    global active_requests, total_requests, successful_requests, failed_requests
    started = time.perf_counter()
    active_requests += 1
    total_requests += 1
    routed_mode = current_mode
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(f"{backend_url()}/work", json=body.model_dump())
        latency_ms = (time.perf_counter() - started) * 1000.0
        ok = response.status_code < 400
        if ok:
            successful_requests += 1
            data = response.json()
            backend_ms = float(data.get("backend_process_ms", 0.0))
        else:
            failed_requests += 1
            backend_ms = 0.0
            data = {"detail": response.text}
        request_events.append({
            "at": time.time(),
            "latency_ms": latency_ms,
            "backend_ms": backend_ms,
            "ok": ok,
            "mode": routed_mode,
        })
        if not ok:
            raise HTTPException(status_code=response.status_code, detail=data)
        return {
            **data,
            "routed_mode": routed_mode,
            "total_latency_ms": round(latency_ms, 2),
            "gateway_overhead_ms": round(max(0.0, latency_ms - backend_ms), 2),
        }
    except httpx.RequestError as exc:
        failed_requests += 1
        latency_ms = (time.perf_counter() - started) * 1000.0
        request_events.append({"at": time.time(), "latency_ms": latency_ms, "backend_ms": 0.0, "ok": False, "mode": routed_mode})
        raise HTTPException(status_code=503, detail=f"Backend unavailable: {exc}")
    finally:
        active_requests -= 1


async def _fire_one(client: httpx.AsyncClient, payload_size: int):
    try:
        await client.post(f"{SELF_URL}/work", json={"payload_size": payload_size}, timeout=10.0)
    except Exception:
        pass


async def _load_runner(preset_name: str):
    global load_state
    cfg = LOAD_PRESETS[preset_name]
    load_state.update({
        "running": True,
        "preset": preset_name,
        "target_rps": cfg["rps"],
        "duration_s": cfg["duration"],
        "started_at": time.time(),
        "generated": 0,
    })
    interval = 1.0 / cfg["rps"]
    end_at = time.perf_counter() + cfg["duration"]
    pending = set()
    async with httpx.AsyncClient() as client:
        while time.perf_counter() < end_at and load_state["running"]:
            loop_started = time.perf_counter()
            task = asyncio.create_task(_fire_one(client, cfg["payload_size"]))
            pending.add(task)
            task.add_done_callback(pending.discard)
            load_state["generated"] += 1
            elapsed = time.perf_counter() - loop_started
            await asyncio.sleep(max(0.0, interval - elapsed))
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    load_state["running"] = False


@app.post("/load/start")
async def start_load(body: LoadRequest):
    global load_task
    if body.preset not in LOAD_PRESETS:
        raise HTTPException(status_code=400, detail=f"preset must be one of {list(LOAD_PRESETS)}")
    if load_task and not load_task.done():
        load_state["running"] = False
        load_task.cancel()
        try:
            await load_task
        except BaseException:
            pass
    load_task = asyncio.create_task(_load_runner(body.preset))
    return {"started": body.preset, **LOAD_PRESETS[body.preset]}


@app.post("/load/stop")
async def stop_load():
    global load_task
    load_state["running"] = False
    if load_task and not load_task.done():
        load_task.cancel()
        try:
            await load_task
        except BaseException:
            pass
    return {"stopped": True}


@app.post("/reset")
async def reset_metrics():
    global total_requests, successful_requests, failed_requests
    request_events.clear()
    metric_history.clear()
    total_requests = successful_requests = failed_requests = 0
    return {"reset": True}
