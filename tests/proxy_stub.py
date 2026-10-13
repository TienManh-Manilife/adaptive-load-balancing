"""TEST ONLY: round-robin HTTP reverse proxy to exercise independent target paths.
This is NOT an Nginx or HAProxy implementation, and never serves as a performance baseline.
"""
import os
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI()
BACKENDS = [os.getenv(f"BACKEND_{sid}_URL") for sid in "ABC"]
sequence = 0


@app.get("/health")
async def health():
    global sequence
    target = BACKENDS[sequence % 3]
    sequence += 1
    async with httpx.AsyncClient(trust_env=False) as client:
        res = await client.get(target + "/health")
        return JSONResponse(res.json(), status_code=res.status_code)


@app.post("/work")
async def work(req: Request):
    global sequence
    target = BACKENDS[sequence % 3]
    sequence += 1
    async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
        res = await client.post(target + "/work", content=await req.body(), headers={"content-type": "application/json"})
        return JSONResponse(res.json(), status_code=res.status_code)
