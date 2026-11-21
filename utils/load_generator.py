"""Standalone open-loop HTTP load producer for the local benchmark.

This is a SEPARATE OS PROCESS from the gateway. It writes one completion
record per sent request. It does not pretend a missed scheduling slot was sent.
"""
import argparse
import asyncio
import json
import math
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

    async def fire(client, phase, index, scheduled_at):
        sent_at = time.time()
        ok, server_id, code, problem = False, "", 0, ""
        routing_algorithm, routing_strategy, policy_action = "", "", None
        processing_time_ms = None
        try:
            response = await client.post(gateway + "/work", json={
                "payload_size": config["payload_size"], "workload": config["workload"]
            })
            code = response.status_code
            # Gateway adds this header once a backend has actually been selected,
            # including when the backend later returns an error.
            server_id = response.headers.get("X-Backend-ID", "")
            ok = 200 <= code < 400
            if ok:
                data = response.json()
                server_id = data.get("server_id", server_id)
                routing_algorithm = data.get("routing_algorithm", "")
                routing_strategy = data.get("routing_strategy", "")
                policy_action = data.get("policy_action")
                try:
                    processing_time_ms = float(data.get("processing_time_ms"))
                except (TypeError, ValueError):
                    processing_time_ms = None
            else:
                problem = response.text[:160]
        except Exception as exc:
            problem = type(exc).__name__ + ": " + str(exc)[:120]
        completed_at = time.time()
        records["successful" if ok else "failed"] += 1
        await queue.put({"type": "request", "phase_sent": phase["name"],
                         "request_index": index, "scheduled_at": scheduled_at,
                         "sent_at": sent_at, "completed_at": completed_at,
                         "latency_ms": (completed_at - sent_at) * 1000,
                         "processing_time_ms": processing_time_ms,
                         "ok": ok, "status_code": code, "server_id": server_id,
                         "routing_algorithm": routing_algorithm,
                         "routing_strategy": routing_strategy,
                         "policy_action": policy_action, "error": problem})

    # A fixed pool prevents unbounded memory when the Gateway/Backends stall.
    limits = httpx.Limits(max_connections=max_pending, max_keepalive_connections=min(100, max_pending))
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), limits=limits) as client:
        writer_task = asyncio.create_task(writer())
        try:
            elapsed_before_phase = 0.0
            failure_started = False
            failure_backend = config.get("failure_backend_url")
            failure_after = config.get("failure_after_seconds")
            failure_duration = float(config.get("failure_duration_seconds", 0) or 0)
            failure_task = None
            for phase in config["phases"]:
                duration, rps = float(phase["duration"]), float(phase["rps"])
                phase_start = time.monotonic()
                epoch_start = time.time()
                control_url = config.get("control_url", "").rstrip("/")
                if control_url and phase.get("name") != "warmup":
                    try:
                        await client.post(control_url + "/benchmark/phase-transition",
                                          json={"phase": phase["name"], "started_at": epoch_start}, timeout=2.0)
                    except Exception:
                        pass
                await queue.put({"type": "phase", "name": phase["name"],
                                 "started_at": epoch_start, "duration": duration, "target_rps": rps})
                interval = 1.0 / rps
                index = 0
                phase_end = phase_start + duration
                slot_index = 0
                # Integer slot indices avoid floating-point drift (e.g. 11 slots
                # accidentally produced for a 10-RPS, one-second phase).
                while slot_index * interval < duration - 1e-9:
                    slot_offset = slot_index * interval
                    due = phase_start + slot_offset
                    now = time.monotonic()
                    if now < due:
                        await asyncio.sleep(min(due - now, max(0.0, phase_end - now)))
                        continue
                    scheduled_at = epoch_start + slot_offset
                    # Never send a late burst after the phase ends. Mark that slot
                    # skipped; every planned slot remains represented exactly once.
                    if (failure_backend and not failure_started and failure_after is not None
                            and elapsed_before_phase + slot_offset >= float(failure_after)):
                        try:
                            await client.post(failure_backend.rstrip("/") + "/benchmark/failure",
                                              json={"enabled": True}, timeout=2.0)
                            failure_started = True
                            await queue.put({"type": "failure_started", "at": time.time(),
                                             "backend": config.get("failure_backend_id", "A")})
                            async def restore_backend():
                                await asyncio.sleep(max(0.1, failure_duration))
                                await client.post(failure_backend.rstrip("/") + "/benchmark/failure",
                                                  json={"enabled": False}, timeout=2.0)
                                await queue.put({"type": "failure_restored", "at": time.time(),
                                                 "backend": config.get("failure_backend_id", "A")})
                            failure_task = asyncio.create_task(restore_backend())
                        except Exception as exc:
                            await queue.put({"type": "failure_injection_error", "error": str(exc)[:200]})
                    now = time.monotonic()
                    if now >= phase_end or len(pending) >= max_pending:
                        records["skipped"] += 1
                        await queue.put({"type": "slot", "phase_sent": phase["name"],
                                         "scheduled_at": scheduled_at, "sent": False})
                    else:
                        index += 1
                        await queue.put({"type": "slot", "phase_sent": phase["name"],
                                         "scheduled_at": scheduled_at, "sent": True})
                        task = asyncio.create_task(fire(client, phase, index, scheduled_at))
                        pending.add(task)
                        task.add_done_callback(pending.discard)
                        records["sent"] += 1
                        records["peak_pending"] = max(records["peak_pending"], len(pending))
                    slot_index += 1
                    # Missed deadlines are skipped rather than replayed in a burst.
                    now = time.monotonic()
                    while (slot_index * interval < duration - 1e-9
                           and phase_start + slot_index * interval < now - interval):
                        skipped_at = epoch_start + slot_index * interval
                        records["skipped"] += 1
                        await queue.put({"type": "slot", "phase_sent": phase["name"],
                                         "scheduled_at": skipped_at, "sent": False})
                        slot_index += 1
                # Warmup must not leak into the first measured window.
                # Other adjacent measured phases retain natural overlap.
                if phase["name"] == "warmup" and pending:
                    await asyncio.gather(*pending)
                elapsed_before_phase += duration
            if failure_task is not None:
                await failure_task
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
