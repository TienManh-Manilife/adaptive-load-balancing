"""Automated runner for real local benchmark execution.

Starts local backends A/B/C and the Gateway, waits for health checks,
executes utils/run_benchmark.py against the real live servers,
and terminates all child processes cleanly.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKENDS = [("A", 8001), ("B", 8002), ("C", 8003)]
GATEWAY_PORT = 8000


def wait_healthy(url: str, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{url}/health", timeout=1.0)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def wait_gateway_backends(timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"http://127.0.0.1:{GATEWAY_PORT}/metrics-json", timeout=1.5)
            if r.status_code == 200:
                data = r.json()
                servers = data.get("servers", {})
                if all(servers.get(sid, {}).get("online") for sid in ("A", "B", "C")):
                    return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def main():
    parser = argparse.ArgumentParser(description="Run real benchmark on local services")
    parser.add_argument("--output", "-o", default="results/benchmark_results_real.csv")
    parser.add_argument("--architecture", "-a", default="basic", choices=["basic", "all"])
    parser.add_argument("--duration", "-d", type=float, default=2.0, help="Phase duration in seconds")
    parser.add_argument("--warmup", "-w", type=float, default=0.5, help="Warmup duration in seconds")
    parser.add_argument("--cooldown", "-c", type=float, default=0.5, help="Cooldown between runs")
    parser.add_argument("--repeat", "-r", type=int, default=1, help="Number of repetitions per scenario")
    parser.add_argument("--limit", "-n", type=int, help="Limit number of scenarios")
    args = parser.parse_args()

    procs: list[subprocess.Popen] = []
    env_base = os.environ.copy()
    env_base["PYTHONPATH"] = str(ROOT)

    try:
        print("[SETUP] Starting Backend Servers A, B, C...")
        for sid, port in BACKENDS:
            env = env_base.copy()
            env["SERVER_ID"] = sid
            env["PORT"] = str(port)
            p = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "backend_servers.server:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
            )
            procs.append(p)

        print("[SETUP] Starting Gateway...")
        gw_env = env_base.copy()
        gw_env["SELF_URL"] = f"http://127.0.0.1:{GATEWAY_PORT}"
        gw_env["GATEWAY_URL"] = f"http://127.0.0.1:{GATEWAY_PORT}"
        gw_env["BACKEND_A_URL"] = "http://127.0.0.1:8001"
        gw_env["BACKEND_B_URL"] = "http://127.0.0.1:8002"
        gw_env["BACKEND_C_URL"] = "http://127.0.0.1:8003"
        gw_proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "gateway.app:app", "--host", "127.0.0.1", "--port", str(GATEWAY_PORT), "--log-level", "warning"],
            cwd=ROOT, env=gw_env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
        procs.append(gw_proc)

        # Wait for all health checks
        for sid, port in BACKENDS:
            if not wait_healthy(f"http://127.0.0.1:{port}"):
                raise RuntimeError(f"Backend {sid} on port {port} failed to become healthy")
        print("[READY] All 3 backend servers online")

        if not wait_healthy(f"http://127.0.0.1:{GATEWAY_PORT}"):
            raise RuntimeError(f"Gateway failed to become healthy on port {GATEWAY_PORT}")
        print("[READY] Gateway online")

        if not wait_gateway_backends():
            raise RuntimeError("Gateway did not discover all 3 backends as online")
        print("[READY] Gateway sampler confirmed all backends online")

        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            sys.executable, "utils/run_benchmark.py",
            "--architecture", args.architecture,
            "--output", str(output_path),
            "--duration", str(args.duration),
            "--warmup", str(args.warmup),
            "--cooldown", str(args.cooldown),
            "--repeat", str(args.repeat),
        ]
        if args.limit:
            cmd.extend(["--limit", str(args.limit)])

        print(f"[BENCHMARK] Executing command: {' '.join(cmd)}")
        result = subprocess.run(cmd, cwd=ROOT)
        if result.returncode != 0:
            raise RuntimeError(f"Benchmark runner failed with return code {result.returncode}")
        print(f"[SUCCESS] Real benchmark completed. Results saved to: {output_path}")

    finally:
        print("[TEARDOWN] Stopping all child processes...")
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
        print("[TEARDOWN] All child processes stopped.")


if __name__ == "__main__":
    main()
