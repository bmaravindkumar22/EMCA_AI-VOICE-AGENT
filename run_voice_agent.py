"""Convenience entrypoint to run the Emotion-Assisted Voice Agent from the repo root in terminal."""

from __future__ import annotations

import sys
from pathlib import Path

_ORCH_DIR = Path(__file__).resolve().parent / "backend" / "voice-orchestrator"
if str(_ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(_ORCH_DIR))

from app.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
