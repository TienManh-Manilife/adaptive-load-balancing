import os
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = sys.executable
processes = []


def start(module, port, env=None):
    full_env = os.environ.copy()
    full_env["PYTHONPATH"] = str(ROOT)
    if env:
        full_env.update(env)
    p = subprocess.Popen(
        [PYTHON, "-m", "uvicorn", module, "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT,
        env=full_env,
    )
    processes.append(p)
    return p


def cleanup(*_):
    print("\nStopping services...")
    for p in reversed(processes):
        if p.poll() is None:
            p.terminate()
    for p in reversed(processes):
        try:
            p.wait(timeout=3)
        except Exception:
            if p.poll() is None:
                p.kill()
    raise SystemExit(0)


signal.signal(signal.SIGINT, cleanup)
if hasattr(signal, "SIGTERM"):
    signal.signal(signal.SIGTERM, cleanup)

print("Starting Adaptive Cloud Performance Lab...")
start("backend_serverless.app:app", 8001)
start("backend_container.app:app", 8002)
time.sleep(1)
start(
    "gateway.app:app",
    8000,
    {
        "SERVERLESS_URL": "http://127.0.0.1:8001",
        "CONTAINER_URL": "http://127.0.0.1:8002",
        "SELF_URL": "http://127.0.0.1:8000",
    },
)
time.sleep(1.5)
print("\nDashboard: http://127.0.0.1:8000")
print("Press Ctrl+C to stop.\n")
try:
    webbrowser.open("http://127.0.0.1:8000")
except Exception:
    pass

try:
    while True:
        if any(p.poll() is not None for p in processes):
            print("A child process stopped. Shutting down.")
            cleanup()
        time.sleep(1)
except KeyboardInterrupt:
    cleanup()
