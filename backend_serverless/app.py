import asyncio
import os
import time
from threading import Lock

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Serverless-like backend")

COLD_AFTER_SECONDS = float(os.getenv("COLD_AFTER_SECONDS", "10"))
COLD_START_DELAY_MS = float(os.getenv("COLD_START_DELAY_MS", "260"))
BASE_PROCESS_MS = float(os.getenv("BASE_PROCESS_MS", "35"))

_last_request_at = 0.0
_lock = Lock()


class WorkRequest(BaseModel):
    payload_size: int = Field(default=100, ge=1, le=10000)


@app.get("/health")
def health():
    return {"status": "ok", "backend": "serverless-like"}


@app.post("/work")
async def work(body: WorkRequest):
    global _last_request_at
    started = time.perf_counter()
    now = time.time()

    with _lock:
        idle_for = now - _last_request_at if _last_request_at else 999999
        cold_start = idle_for > COLD_AFTER_SECONDS
        _last_request_at = now

    # Simulate a serverless cold start after an idle period.
    if cold_start:
        await asyncio.sleep(COLD_START_DELAY_MS / 1000.0)

    # Same logical service as the container backend. Payload size adds a tiny cost.
    work_ms = BASE_PROCESS_MS + min(body.payload_size / 100.0, 25.0)
    await asyncio.sleep(work_ms / 1000.0)

    return {
        "backend": "serverless",
        "cold_start": cold_start,
        "payload_size": body.payload_size,
        "backend_process_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
