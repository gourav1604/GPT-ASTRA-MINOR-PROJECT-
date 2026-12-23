"""One-command local launcher for the guard room."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

from setup_env import ROOT, setup

backend = ROOT / "backend"
frontend = ROOT / "frontend"
env = backend / ".venv"
python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def newer(inputs, target):
    return not target.exists() or any(
        f.is_file() and f.stat().st_mtime > target.stat().st_mtime for f in inputs
    )


def prepare():
    if sys.version_info < (3, 12):
        sys.exit("Install 64-bit Python 3.13 and try again.")
    setup()
    if not python.is_file():
        venv.create(env, with_pip=True)
    deps = backend / "requirements.txt"
    marker = env / ".astra-deps"
    if newer([deps, python], marker):
        subprocess.run([python, "-m", "pip", "install", "-r", deps], cwd=backend, check=True)
        marker.touch()
    subprocess.run([python, ROOT / "scripts/download_models.py"], cwd=backend, check=True)
    inputs = [*frontend.glob("*.*"), *(frontend / "src").rglob("*"), *(frontend / "public").rglob("*")]
    if newer(inputs, frontend / "dist/index.html"):
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            sys.exit("Install Node.js 22 with npm and try again.")
        if newer([frontend / "package-lock.json"], frontend / "node_modules/.package-lock.json"):
            subprocess.run([npm, "ci"], cwd=frontend, check=True)
        subprocess.run([npm, "run", "build"], cwd=frontend, check=True)


if __name__ == "__main__":
    prepare()
    port = os.environ.setdefault("DASHBOARD_PORT", "8123")
    print(f"\nOpen http://127.0.0.1:{port} in the laptop browser. Press Ctrl+C here to stop.", flush=True)
    os.chdir(backend)
    os.environ.setdefault("YOLO_CONFIG_DIR", str(backend / "data/.ultralytics"))
    # Keep native thread pools from competing with preview decoding and Chrome.
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("MKL_NUM_THREADS", "4")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    sys.exit(subprocess.call([python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                              "--port", port, "--no-access-log"]))
