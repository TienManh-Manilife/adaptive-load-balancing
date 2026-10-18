import asyncio
import math
import os
import time
from typing import Literal, Optional

import psutil
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

SERVER_ID = os.getenv("SERVER_ID", "A")
PORT = int(os.getenv("PORT", "8001"))

# ---------------------------------------------------------------------------
# Heterogeneous Cloud Hardware Specifications (Cloud Maximum Quota)
# ---------------------------------------------------------------------------
# Default Cloud Max limits:
#   Server A: 2 GiB RAM, 1.0 vCPU, 10 GiB Storage
#   Server B: 4 GiB RAM, 2.0 vCPU, 20 GiB Storage
#   Server C: 8 GiB RAM, 4.0 vCPU, 40 GiB Storage
DEFAULT_MAX_SPECS = {
    "A": {"ram_gib": 2.0, "cpu_cores": 1.0, "storage_gib": 10.0},
    "B": {"ram_gib": 4.0, "cpu_cores": 2.0, "storage_gib": 20.0},
    "C": {"ram_gib": 8.0, "cpu_cores": 4.0, "storage_gib": 40.0},
}
spec = DEFAULT_MAX_SPECS.get(SERVER_ID, {"ram_gib": 4.0, "cpu_cores": 2.0, "storage_gib": 20.0})

MAX_RAM_GIB = float(os.getenv("MAX_RAM_GIB", str(spec["ram_gib"])))
MAX_CPU_CORES = float(os.getenv("MAX_CPU_CORES", str(spec["cpu_cores"])))
MAX_STORAGE_GIB = float(os.getenv("MAX_STORAGE_GIB", str(spec["storage_gib"])))

# ---------------------------------------------------------------------------
# Dynamic AI-Controlled Resource Allocation State [0.0 - MAX]
# ---------------------------------------------------------------------------
# Default base allocation is 50% of Cloud Maximum, dynamically scalable by AI
allocated_ram_gib = float(os.getenv("ALLOCATED_RAM_GIB", str(round(MAX_RAM_GIB * 0.5, 2))))
allocated_cpu_cores = float(os.getenv("ALLOCATED_CPU_CORES", str(round(MAX_CPU_CORES * 0.5, 2))))
intensity_pct = round((allocated_ram_gib / MAX_RAM_GIB) * 100.0, 1)

app = FastAPI(title=f"Backend Service - {SERVER_ID}")

request_count = 0
error_count = 0
active_requests = 0
total_processing_time = 0.0
completed_count = 0

process = psutil.Process(os.getpid())
process.cpu_percent(interval=None)


class WorkRequest(BaseModel):
    workload: Literal["light", "medium", "heavy"] = "light"
    payload_size: int = Field(default=100, ge=1, le=10000)


class ResourceTuneRequest(BaseModel):
    allocated_ram_gib: Optional[float] = Field(default=None, ge=0.0, le=64.0)
    allocated_cpu_cores: Optional[float] = Field(default=None, ge=0.0, le=64.0)
    intensity_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)


@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "server_id": SERVER_ID,
        "port": PORT,
        "cloud_limits": {
            "max_ram_gib": MAX_RAM_GIB,
            "max_cpu_cores": MAX_CPU_CORES,
            "max_storage_gib": MAX_STORAGE_GIB,
        },
        "ai_allocation": {
            "allocated_ram_gib": round(allocated_ram_gib, 2),
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
            "intensity_pct": round(intensity_pct, 1),
        },
    }


def _get_resource_speedup_factor() -> float:
    """Compute processing speed multiplier based on AI-allocated CPU and RAM.
    
    Higher allocated resources -> higher processing power and concurrency.
    When resources are throttled down by AI, tasks run with baseline/constrained speed.
    """
    cpu_factor = allocated_cpu_cores / 1.0
    ram_factor = 0.7 + 0.3 * (allocated_ram_gib / max(MAX_RAM_GIB, 0.1))
    return max(0.2, cpu_factor * ram_factor)


def _cpu_work(kind: str, payload_size: int, speedup: float) -> None:
    if kind == "medium":
        acc = 0.0
        loops = max(5_000, int((50_000 + min(payload_size, 10_000) * 10) / speedup))
        for i in range(1, loops):
            acc += math.sqrt(i)
    elif kind == "heavy":
        acc = 0
        loops = max(10_000, int((150_000 + min(payload_size, 10_000) * 20) / speedup))
        for i in range(loops):
            acc ^= math.factorial(i % 80) & 0xFFFF


async def _run_workload(kind: str, payload_size: int) -> None:
    """Synthetic workloads scaled by AI-allocated resources."""
    speedup = _get_resource_speedup_factor()

    if kind == "light":
        delay = max(0.005, 0.02 / speedup)
        await asyncio.sleep(delay)
        return

    if kind == "medium":
        delay = max(0.02, 0.10 / speedup)
        await asyncio.sleep(delay)
        await asyncio.to_thread(_cpu_work, kind, payload_size, speedup)
        return

    if kind == "heavy":
        delay = max(0.04, 0.20 / speedup)
        await asyncio.sleep(delay)
        await asyncio.to_thread(_cpu_work, kind, payload_size, speedup)
        return

    raise ValueError(f"Unknown workload: {kind}")


@app.post("/work")
async def do_work(body: WorkRequest):
    global request_count, error_count, active_requests, total_processing_time, completed_count

    request_count += 1
    active_requests += 1
    started = time.perf_counter()

    try:
        await _run_workload(body.workload, body.payload_size)
        duration = time.perf_counter() - started
        total_processing_time += duration
        completed_count += 1
        return {
            "server_id": SERVER_ID,
            "workload": body.workload,
            "payload_size": body.payload_size,
            "processing_time_ms": round(duration * 1000.0, 2),
            "processing_time_sec": round(duration, 4),
            "resource_intensity_pct": round(intensity_pct, 1),
        }
    except Exception as exc:
        error_count += 1
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        active_requests = max(0, active_requests - 1)


@app.get("/resource/status")
def get_resource_status():
    """Return cloud limits and current AI-allocated resources."""
    return {
        "server_id": SERVER_ID,
        "port": PORT,
        "cloud_limits": {
            "max_ram_gib": MAX_RAM_GIB,
            "max_cpu_cores": MAX_CPU_CORES,
            "max_storage_gib": MAX_STORAGE_GIB,
        },
        "ai_allocation": {
            "allocated_ram_gib": round(allocated_ram_gib, 2),
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
            "intensity_pct": round(intensity_pct, 1),
            "speedup_factor": round(_get_resource_speedup_factor(), 2),
        },
    }


@app.post("/resource/tune")
def tune_resource(req: ResourceTuneRequest):
    """API for AI or Orchestrator to dynamically adjust server resource within [0.0, MAX]."""
    global allocated_ram_gib, allocated_cpu_cores, intensity_pct

    if req.intensity_pct is not None:
        p = max(5.0, min(100.0, req.intensity_pct))
        allocated_ram_gib = round(MAX_RAM_GIB * (p / 100.0), 2)
        allocated_cpu_cores = round(MAX_CPU_CORES * (p / 100.0), 2)
        intensity_pct = p

    if req.allocated_ram_gib is not None:
        clamped_ram = max(0.1, min(MAX_RAM_GIB, req.allocated_ram_gib))
        allocated_ram_gib = round(clamped_ram, 2)
        intensity_pct = round((allocated_ram_gib / MAX_RAM_GIB) * 100.0, 1)

    if req.allocated_cpu_cores is not None:
        clamped_cpu = max(0.1, min(MAX_CPU_CORES, req.allocated_cpu_cores))
        allocated_cpu_cores = round(clamped_cpu, 2)

    return {
        "status": "updated",
        "server_id": SERVER_ID,
        "cloud_limits": {
            "max_ram_gib": MAX_RAM_GIB,
            "max_cpu_cores": MAX_CPU_CORES,
            "max_storage_gib": MAX_STORAGE_GIB,
        },
        "ai_allocation": {
            "allocated_ram_gib": round(allocated_ram_gib, 2),
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
            "intensity_pct": round(intensity_pct, 1),
            "speedup_factor": round(_get_resource_speedup_factor(), 2),
        },
    }


@app.get("/metrics")
def get_metrics():
    avg_processing_ms = (
        total_processing_time / completed_count * 1000.0 if completed_count else 0.0
    )

    memory_info = process.memory_info()
    base_rss_mb = memory_info.rss / (1024 * 1024)
    # Dynamically scale reported memory working set with allocated RAM
    simulated_ram_mb = base_rss_mb + (allocated_ram_gib * 128.0)

    return {
        "server_id": SERVER_ID,
        "port": PORT,
        "cpu_percent": round(process.cpu_percent(interval=None), 2),
        "ram_percent": round(process.memory_percent(), 3),
        "ram_mb": round(simulated_ram_mb, 2),
        "active_requests": active_requests,
        "request_count": request_count,
        "completed_count": completed_count,
        "error_count": error_count,
        "avg_processing_time_ms": round(avg_processing_ms, 2),
        "cloud_limits": {
            "max_ram_gib": MAX_RAM_GIB,
            "max_cpu_cores": MAX_CPU_CORES,
            "max_storage_gib": MAX_STORAGE_GIB,
        },
        "ai_allocation": {
            "allocated_ram_gib": round(allocated_ram_gib, 2),
            "allocated_cpu_cores": round(allocated_cpu_cores, 2),
            "intensity_pct": round(intensity_pct, 1),
            "speedup_factor": round(_get_resource_speedup_factor(), 2),
        },
    }


@app.post("/reset")
def reset_metrics():
    global request_count, error_count, active_requests, total_processing_time, completed_count
    if active_requests:
        raise HTTPException(status_code=409, detail="Backend has active requests")
    request_count = 0
    completed_count = 0
    error_count = 0
    active_requests = 0
    total_processing_time = 0.0
    process.cpu_percent(interval=None)
    return {"reset": True, "server_id": SERVER_ID}
