import asyncio
import math
import os
import time
from pathlib import Path
from typing import Literal

import psutil
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

SERVER_ID = os.getenv("SERVER_ID", "A")
PORT = int(os.getenv("PORT", "8001"))

app = FastAPI(title=f"Backend Service - {SERVER_ID}")

active_requests = 0
request_count = 0
error_count = 0
total_processing_time_ms = 0.0
benchmark_failure_enabled = False

process = psutil.Process(os.getpid())
# Keep process-level metrics separate; the benchmark resource metrics must be
# container-level and must not silently fall back to process RSS/CPU.
process.cpu_percent(interval=None)
_last_cgroup_cpu = None
_last_cgroup_wall = None


def _read_text(path: str):
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return None


def _container_metrics():
    """Return cgroup-v2 CPU% and RAM MB, or None when unavailable.

    CPU percentage is normalized to the container CPU quota. With no quota,
    the host logical CPU count is used as the available CPU capacity.
    """
    global _last_cgroup_cpu, _last_cgroup_wall
    cpu_stat = _read_text("/sys/fs/cgroup/cpu.stat")
    memory_current = _read_text("/sys/fs/cgroup/memory.current")
    memory_max = _read_text("/sys/fs/cgroup/memory.max")
    cpu_max = _read_text("/sys/fs/cgroup/cpu.max")
    if cpu_stat is None or memory_current is None:
        return {"cpu_pct": None, "ram_mb": None, "ram_limit_mb": None,
                "ram_usage_pct": None, "available": False}

    stat = {}
    for line in cpu_stat.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                stat[parts[0]] = int(parts[1])
            except ValueError:
                pass
    usage_usec = stat.get("usage_usec")
    now = time.monotonic()
    cpu_pct = None
    if usage_usec is not None and _last_cgroup_cpu is not None and _last_cgroup_wall is not None:
        elapsed = now - _last_cgroup_wall
        delta_cpu_seconds = max(0, usage_usec - _last_cgroup_cpu) / 1_000_000.0
        if elapsed > 0:
            available_cpus = float(os.cpu_count() or 1)
            if cpu_max:
                fields = cpu_max.split()
                if len(fields) == 2 and fields[0] != "max":
                    try:
                        quota, period = int(fields[0]), int(fields[1])
                        if quota > 0 and period > 0:
                            available_cpus = quota / period
                    except ValueError:
                        pass
            if available_cpus > 0:
                cpu_pct = min(100.0, delta_cpu_seconds / (elapsed * available_cpus) * 100.0)
    _last_cgroup_cpu, _last_cgroup_wall = usage_usec, now
    try:
        ram_bytes = int(memory_current)
        ram_mb = ram_bytes / (1024 * 1024)
    except ValueError:
        ram_bytes = None
        ram_mb = None
    try:
        ram_limit_bytes = int(memory_max) if memory_max and memory_max != "max" else None
    except ValueError:
        ram_limit_bytes = None
    ram_limit_mb = ram_limit_bytes / (1024 * 1024) if ram_limit_bytes else None
    ram_usage_pct = (
        min(100.0, ram_bytes / ram_limit_bytes * 100.0)
        if ram_bytes is not None and ram_limit_bytes and ram_limit_bytes > 0
        else None
    )
    return {
        "cpu_pct": cpu_pct,
        "ram_mb": ram_mb,
        "ram_limit_mb": ram_limit_mb,
        "ram_usage_pct": ram_usage_pct,
        "available": True,
    }


class WorkRequest(BaseModel):
    workload: Literal["light", "medium", "heavy"] = "light"
    payload_size: int = Field(default=100, ge=1, le=10000)


@app.get("/health")
def health_check():
    if benchmark_failure_enabled:
        raise HTTPException(status_code=503, detail="Benchmark-injected backend failure")
    return {
        "status": "healthy",
        "server_id": SERVER_ID,
        "port": PORT,
    }


def _cpu_work(kind: str, payload_size: int) -> None:
    if kind == "medium":
        acc = 0.0
        loops = 50_000 + min(payload_size, 10_000) * 10
        for i in range(1, loops):
            acc += math.sqrt(i)
    elif kind == "heavy":
        acc = 0
        loops = 150_000 + min(payload_size, 10_000) * 20
        for i in range(loops):
            acc ^= math.factorial(i % 80) & 0xFFFF


async def _run_workload(kind: str, payload_size: int) -> None:
    """Synthetic workloads with increasing processing cost.

    payload_size is accepted as part of the shared Gateway contract. The
    workload class controls the dominant cost so experiments can vary RPS and
    per-request processing cost independently.
    """
    if kind == "light":
        await asyncio.sleep(0.02)
        return

    if kind == "medium":
        await asyncio.sleep(0.10)
        await asyncio.to_thread(_cpu_work, kind, payload_size)
        return

    if kind == "heavy":
        await asyncio.sleep(0.20)
        await asyncio.to_thread(_cpu_work, kind, payload_size)
        return

    raise ValueError(f"Unknown workload: {kind}")


@app.post("/work")
async def do_work(body: WorkRequest):
    global active_requests, request_count, error_count, total_processing_time_ms

    if benchmark_failure_enabled:
        raise HTTPException(status_code=503, detail="Benchmark-injected backend failure")
    active_requests += 1
    started = time.perf_counter()
    failed = False

    try:
        await _run_workload(body.workload, body.payload_size)
        duration = time.perf_counter() - started
        return {
            "server_id": SERVER_ID,
            "workload": body.workload,
            "payload_size": body.payload_size,
            "processing_time_ms": round(duration * 1000.0, 2),
            "processing_time_sec": round(duration, 4),
        }
    except Exception as exc:
        failed = True
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        duration_ms = (time.perf_counter() - started) * 1000.0
        request_count += 1
        total_processing_time_ms += duration_ms
        if failed:
            error_count += 1
        active_requests = max(0, active_requests - 1)


@app.get("/metrics")
def get_metrics():
    """Backend-local telemetry. Counters are cumulative until /reset."""
    memory_info = process.memory_info()
    container = _container_metrics()
    return {
        "server_id": SERVER_ID,
        "port": PORT,
        # cpu_ba / ram_ba_mb are container metrics consumed by the benchmark.
        # They are None outside a readable cgroup-v2 container, not process proxies.
        "cpu_ba": round(container["cpu_pct"], 2) if container["cpu_pct"] is not None else None,
        "ram_ba_mb": round(container["ram_mb"], 2) if container["ram_mb"] is not None else None,
        "ram_limit_mb": round(container["ram_limit_mb"], 2) if container["ram_limit_mb"] is not None else None,
        "ram_usage_pct": round(container["ram_usage_pct"], 2) if container["ram_usage_pct"] is not None else None,
        "container_metrics_available": container["available"],
        "process_cpu_pct": round(process.cpu_percent(interval=None), 2),
        "process_ram_mb": round(memory_info.rss / (1024 * 1024), 2),
        "arpb": active_requests,
        "request_count": request_count,
        "error_count": error_count,
        "total_processing_time_ms": round(total_processing_time_ms, 2),
    }


class BenchmarkFailureRequest(BaseModel):
    enabled: bool


@app.post("/benchmark/failure")
def set_benchmark_failure(body: BenchmarkFailureRequest):
    global benchmark_failure_enabled
    benchmark_failure_enabled = body.enabled
    return {"server_id": SERVER_ID, "failure_enabled": benchmark_failure_enabled}


@app.post("/reset")
def reset_metrics():
    global active_requests, request_count, error_count, total_processing_time_ms, benchmark_failure_enabled
    if active_requests:
        raise HTTPException(status_code=409, detail="Backend has active requests")
    active_requests = 0
    request_count = 0
    error_count = 0
    total_processing_time_ms = 0.0
    benchmark_failure_enabled = False
    process.cpu_percent(interval=None)
    return {"reset": True, "server_id": SERVER_ID}
