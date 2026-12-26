"""Start the voice agent: python run_voice_agent.py"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import uvicorn

_ORCH_DIR = Path(__file__).resolve().parent / "backend" / "voice-orchestrator"
sys.path.insert(0, str(_ORCH_DIR))

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080)
