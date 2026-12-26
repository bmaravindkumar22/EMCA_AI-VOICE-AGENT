"""Start the voice agent: python run_voice_agent.py"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import uvicorn

_ORCH_DIR = Path(__file__).resolve().parent / "backend" / "voice-orchestrator"
sys.path.insert(0, str(_ORCH_DIR))

if __name__ == "__main__":
    log_file = Path(__file__).resolve().parent / "logs" / "voice-agent.log"
    log_file.parent.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(log_file, encoding="utf-8")],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per outside request drowns the call
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080)
