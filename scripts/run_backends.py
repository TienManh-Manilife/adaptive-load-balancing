"""Run Backend A/B/C locally on ports 8001/8002/8003."""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = [("A", 8001), ("B", 8002), ("C", 8003)]
processes = []


CLOUD_SPECS = {
    "A": {"max_ram_gib": "2.0", "max_cpu_cores": "1.0", "max_storage_gib": "10.0"},
    "B": {"max_ram_gib": "4.0", "max_cpu_cores": "2.0", "max_storage_gib": "20.0"},
    "C": {"max_ram_gib": "8.0", "max_cpu_cores": "4.0", "max_storage_gib": "40.0"},
}


def start_backend(server_id: str, port: int):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["SERVER_ID"] = server_id
    env["PORT"] = str(port)
    specs = CLOUD_SPECS.get(server_id, {})
    for k, v in specs.items():
        env.setdefault(k.upper(), str(v))
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend_servers.server:app",
            "--host",
            os.getenv("BACKEND_BIND_HOST", "127.0.0.1"),
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env=env,
    )


try:
    print("Starting local backend servers...")
    for server_id, port in CONFIGS:
        proc = start_backend(server_id, port)
        processes.append(proc)
        print(f"  Server {server_id}: http://127.0.0.1:{port}")

    print("Press Ctrl+C to stop all backends.\n")
    while True:
        for proc in processes:
            code = proc.poll()
            if code is not None:
                raise RuntimeError(f"A backend process exited unexpectedly with code {code}")
        time.sleep(0.5)
except KeyboardInterrupt:
    print("\nStopping backends...")
finally:
    for proc in processes:
        if proc.poll() is None:
            proc.terminate()
    for proc in processes:
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
