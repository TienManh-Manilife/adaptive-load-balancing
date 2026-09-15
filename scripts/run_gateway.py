import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
env = os.environ.copy()
env["PYTHONPATH"] = str(ROOT)
env.setdefault("BACKEND_A_URL", "http://127.0.0.1:8001")
env.setdefault("BACKEND_B_URL", "http://127.0.0.1:8002")
env.setdefault("BACKEND_C_URL", "http://127.0.0.1:8003")
env.setdefault("SELF_URL", "http://127.0.0.1:8000")

raise SystemExit(subprocess.call([
    sys.executable, "-m", "uvicorn", "gateway.app:app",
    "--host", "0.0.0.0", "--port", "8000"
], cwd=ROOT, env=env))
