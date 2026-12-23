"""Run the loopback demo from the repository root."""

import os
import subprocess
import sys
from pathlib import Path

import uvicorn

from ops import init

if __name__ == "__main__":
    if not Path("dist/index.html").exists():
        subprocess.run(["npm", "run", "build"], check=True)
    init()
    worker = subprocess.Popen([sys.executable, "worker.py"])
    try:
        uvicorn.run("main:app", host="127.0.0.1", port=int(os.getenv("PORT", "8712")))
    finally:
        if worker.poll() is None:
            worker.terminate()
            worker.wait()
