import os
import time
import asyncio
import math
import psutil

from fastapi import FastAPI, Query, Response, status


# =========================================================
# CẤU HÌNH SERVER
# =========================================================

SERVER_ID = os.getenv("SERVER_ID", "Server_A")
PORT = int(os.getenv("PORT", "8001"))

app = FastAPI(title=f"Backend Service - {SERVER_ID}")


# =========================================================
# BIẾN THEO DÕI METRIC
# =========================================================

request_count = 0
error_count = 0
active_requests = 0
total_processing_time = 0.0

process = psutil.Process(os.getpid())


# =========================================================
# /health
# =========================================================

@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "server_id": SERVER_ID,
        "port": PORT
    }


# =========================================================
# /work
# =========================================================

@app.get("/work")
async def do_work(
    type: str = Query(
        default="light",
        enum=["light", "medium", "heavy"]
    ),
    response: Response = None
):

    global request_count
    global error_count
    global active_requests
    global total_processing_time

    request_count += 1
    active_requests += 1

    start_time = time.perf_counter()

    try:

        # -------------------------------------------------
        # LIGHT
        # -------------------------------------------------
        if type == "light":
            await asyncio.sleep(0.02)


        # -------------------------------------------------
        # MEDIUM
        # -------------------------------------------------
        elif type == "medium":
            await asyncio.sleep(0.1)

            # CPU load nhẹ
            _ = [math.sqrt(i) for i in range(50_000)]


        # -------------------------------------------------
        # HEAVY
        # -------------------------------------------------
        elif type == "heavy":
            await asyncio.sleep(0.2)

            # CPU load nặng
            _ = [
                math.factorial(i % 200)
                for i in range(150_000)
            ]


        duration = time.perf_counter() - start_time

        total_processing_time += duration

        return {
            "server_id": SERVER_ID,
            "workload": type,
            "processing_time_sec": round(duration, 4)
        }


    except Exception as e:

        error_count += 1

        if response:
            response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR

        return {
            "server_id": SERVER_ID,
            "error": str(e)
        }


    finally:

        active_requests -= 1


# =========================================================
# /metrics
# =========================================================

@app.get("/metrics")
def get_metrics():

    if request_count > 0:
        avg_latency = total_processing_time / request_count
    else:
        avg_latency = 0.0

    # CPU của chính tiến trình backend
    cpu_usage = process.cpu_percent(interval=0.1)

    # RAM của chính tiến trình backend
    ram_usage_mb = (
        process.memory_info().rss
        / (1024 * 1024)
    )

    return {
        "server_id": SERVER_ID,
        "port": PORT,
        "metrics": {
            "cpu_percent": cpu_usage,
            "ram_mb": round(ram_usage_mb, 2),
            "active_requests": active_requests,
            "request_count": request_count,
            "error_count": error_count,
            "avg_processing_time_sec": round(
                avg_latency,
                4
            )
        }
    }