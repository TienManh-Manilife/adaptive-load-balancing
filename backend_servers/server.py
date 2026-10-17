import asyncio
import math
import os
import time
from typing import Literal

import psutil
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

SERVER_ID = os.getenv("SERVER_ID", "A")
PORT = int(os.getenv("PORT", "8001"))

app = FastAPI(title=f"Backend Service - {SERVER_ID}")

request_count = 0
error_count = 0
active_requests = 0
total_processing_time = 0.0
completed_count = 0

process = psutil.Process(os.getpid())
# Prime cpu_percent so later non-blocking reads are meaningful.
process.cpu_percent(interval=None)


class WorkRequest(BaseModel):
    workload: Literal["light", "medium", "heavy"] = "light"
    payload_size: int = Field(default=100, ge=1, le=10000)


@app.get("/health")
def health_check():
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
        }
    except Exception as exc:
        error_count += 1
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        active_requests = max(0, active_requests - 1)


@app.get("/metrics")
def get_metrics():
    avg_processing_ms = (
        total_processing_time / completed_count * 1000.0 if completed_count else 0.0
    )

    memory_info = process.memory_info()
    return {
        "server_id": SERVER_ID,
        "port": PORT,
        "cpu_percent": round(process.cpu_percent(interval=None), 2),    # %CPU đang hoạt động
        "ram_percent": round(process.memory_percent(), 3),              # % RAM so với tổng RAM hệ thống
        "ram_mb": round(memory_info.rss / (1024 * 1024), 2),            # MB RAM process đang chiếu
        "active_requests": active_requests,                             # Số lượng request đang được xử lý
        "request_count": request_count,                                 # Tổng số request đã nhận
        "completed_count": completed_count,                             # Tổng số request đã hoàn thành
        "error_count": error_count,                                     # Tổng số request bị lỗi
        "avg_processing_time_ms": round(avg_processing_ms, 2),          # Thời gian xử lý trung bình (ms)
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
