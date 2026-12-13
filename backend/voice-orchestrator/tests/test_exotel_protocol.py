"""Tests for Exotel WebSocket framing, 320-byte alignment, resampling, and live WS roundtrip."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import unittest
from pathlib import Path

_ORCH_DIR = Path(__file__).resolve().parents[1]
if str(_ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(_ORCH_DIR))

from app.adapters.audio_utils import chunk_pcm_320, resample_pcm16, synthesize_test_audio
from app.adapters.exotel_ws import build_exotel_clear_frame, build_exotel_media_frames, parse_exotel_message
from app.cli import run_ws_self_test
from app.config import Settings
from app.orchestrator import VoiceOrchestrator


class TestExotelProtocol(unittest.TestCase):
    def test_320_byte_chunk_alignment_and_resampling(self) -> None:
        pcm_8k = synthesize_test_audio("calm", duration_s=0.5, sample_rate=8000)
        pcm_16k = resample_pcm16(pcm_8k, 8000, 16000)
        self.assertGreater(len(pcm_16k), len(pcm_8k))

        frames = build_exotel_media_frames("stream-1", pcm_16k, chunk_size=3200)
        self.assertGreater(len(frames), 0)
        for frame_json in frames:
            obj = json.loads(frame_json)
            self.assertEqual(obj["event"], "media")
            raw = base64.b64decode(obj["media"]["payload"])
            self.assertEqual(len(raw) % 320, 0)

        chunks = chunk_pcm_320(b"\x01\x02" * 50, chunk_size=3200)
        self.assertEqual(len(chunks[0]) % 320, 0)

    def test_exotel_ws_barge_in_clear_and_roundtrip(self) -> None:
        orch = VoiceOrchestrator(Settings())
        start_msg = json.dumps(
            {
                "event": "start",
                "stream_sid": "s-100",
                "start": {
                    "call_sid": "c-100",
                    "from": "+919876543210",
                    "media_format": {"sample_rate": 8000},
                },
            }
        )
        ev = parse_exotel_message(start_msg)
        self.assertEqual(ev.event, "start")
        self.assertEqual(ev.call_sid, "c-100")

        cid, out_frames = orch.process_exotel_ws_message(start_msg)
        self.assertEqual(cid, "c-100")
        self.assertGreater(len(out_frames), 0)

        # Simulate caller speaking loudly over the greeting -> should emit `clear` frame
        speech_chunk = synthesize_test_audio("panic", duration_s=0.25, sample_rate=8000)
        media_msg = json.dumps(
            {
                "event": "media",
                "stream_sid": "s-100",
                "media": {"payload": base64.b64encode(speech_chunk).decode("ascii")},
            }
        )
        _, media_out = orch.process_exotel_ws_message(media_msg, active_call_id=cid)
        self.assertIn(build_exotel_clear_frame("s-100"), media_out)

    def test_live_asyncio_websocket_server_self_test(self) -> None:
        rc = asyncio.run(run_ws_self_test(Settings()))
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
