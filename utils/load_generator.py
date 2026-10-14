"""Standalone open-loop HTTP load producer for the local benchmark.

This is a SEPARATE OS PROCESS from the gateway. It writes one completion
record per sent request. It does not pretend a missed scheduling slot was sent.
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx


async def run(config: dict, events_path: Path):
    gateway = config.get("target_url", config.get("gateway_url", "")).rstrip("/")
    if not gateway:
        raise ValueError("target_url or gateway_url is required")
    max_pending = int(config.get("max_pending", 250))
    max_pending = max(1, min(max_pending, 5000))
    records = {"sent": 0, "successful": 0, "failed": 0, "skipped": 0, "peak_pending": 0}
    pending = set()
    queue = asyncio.Queue()

    async def writer():
        with events_path.open("w", encoding="utf-8", buffering=1) as file:
            while True:
                event = await queue.get()
                if event is None:
                    queue.task_done()
                    break
                file.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
                queue.task_done()

    async def fire(client, phase, index):
        sent_at = time.time()
        ok, server_id, code, problem = False, "", 0, ""
        routing_algorithm, routing_strategy, policy_action = "", "", None
        try:
            response = await client.post(gateway + "/work", json={
                "payload_size": config["payload_size"], "workload": config["workload"]
            })
            code = response.status_code
            ok = 200 <= code < 400
            if ok:
                data = response.json()
                server_id = data.get("server_id", "")
                routing_algorithm = data.get("routing_algorithm", "")
                routing_strategy = data.get("routing_strategy", "")
                policy_action = data.get("policy_action")
            else:
                problem = response.text[:160]
        except Exception as exc:
            problem = type(exc).__name__ + ": " + str(exc)[:120]
        completed_at = time.time()
        records["successful" if ok else "failed"] += 1
        await queue.put({"type": "request", "phase_sent": phase["name"],
                         "request_index": index, "sent_at": sent_at,
                         "completed_at": completed_at, "latency_ms": (completed_at - sent_at) * 1000,
                         "ok": ok, "status_code": code, "server_id": server_id,
                         "routing_algorithm": routing_algorithm if ok else "",
                         "routing_strategy": routing_strategy if ok else "",
                         "policy_action": policy_action if ok else None,
                         "error": problem})

    # A fixed pool prevents unbounded memory when the Gateway/Backends stall.
    limits = httpx.Limits(max_connections=max_pending, max_keepalive_connections=min(100, max_pending))
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), limits=limits) as client:
        writer_task = asyncio.create_task(writer())
        try:
            for phase in config["phases"]:
                duration, rps = float(phase["duration"]), float(phase["rps"])
                phase_start = time.monotonic()
                epoch_start = time.time()
                await queue.put({"type": "phase", "name": phase["name"],
                                 "started_at": epoch_start, "duration": duration, "target_rps": rps})
                due = phase_start
                interval = 1.0 / rps
                index = 0
                while True:
                    now = time.monotonic()
                    if now >= phase_start + duration:
                        break
                    if now < due:
                        await asyncio.sleep(min(due - now, phase_start + duration - now))
                        continue
                    if len(pending) >= max_pending:
                        records["skipped"] += 1
                    else:
                        index += 1
                        task = asyncio.create_task(fire(client, phase, index))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
                        records["sent"] += 1
                        records["peak_pending"] = max(records["peak_pending"], len(pending))
                    due += interval
                    # Missed slots are counted as skipped rather than burst-replayed.
                    now = time.monotonic()
                    if due < now - interval:
                        missed = int((now - due) / interval) + 1
                        records["skipped"] += missed
                        due += missed * interval
                # Warmup must not leak into the first measured window.
                # Other adjacent measured phases retain natural overlap.
                if phase["name"] == "warmup" and pending:
                    await asyncio.gather(*pending)
            if pending:
                await asyncio.gather(*pending)
            await queue.put({"type": "finish", "at": time.time(), **records})
            await queue.join()
        finally:
            await queue.put(None)
            await writer_task
    return records


def main():
    parser = argparse.ArgumentParser(description="Separate benchmark load producer")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    args = parser.parse_args()
    result = asyncio.run(run(json.loads(args.config.read_text(encoding="utf-8")), args.events))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
