import asyncio
import os
import time

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="Always-on container backend")
BASE_PROCESS_MS = float(os.getenv("BASE_PROCESS_MS", "18"))


class WorkRequest(BaseModel):
    payload_size: int = Field(default=100, ge=1, le=10000)


@app.get("/health")
def health():
    return {"status": "ok", "backend": "container"}


@app.post("/work")
async def work(body: WorkRequest):
    started = time.perf_counter()
    work_ms = BASE_PROCESS_MS + min(body.payload_size / 100.0, 25.0)
    await asyncio.sleep(work_ms / 1000.0)
    return {
        "backend": "container",
        "cold_start": False,
        "payload_size": body.payload_size,
        "backend_process_ms": round((time.perf_counter() - started) * 1000.0, 2),
    }
