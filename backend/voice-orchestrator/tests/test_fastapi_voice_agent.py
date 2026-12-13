"""End-to-end ASGI tests for the FastAPI Voice Agent: /ws/voice, /ws/exotel, /l/{token}, /ws/events."""

from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

_ORCH_DIR = Path(__file__).resolve().parents[1]
if str(_ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(_ORCH_DIR))

from app.adapters.audio_utils import synthesize_test_audio
from app.config import Settings
from app.main import create_app


class TestFastAPIVoiceAgent(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            public_base_url="https://sos.yourdomain.in",
            enable_live_llm=False,
        )
        self.app = create_app(self.settings)

    def test_health_console_and_exotel_fallback(self) -> None:
        with TestClient(self.app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            body = health.json()
            self.assertEqual(body["status"], "ok")
            self.assertEqual(body["default_language"], "ta-IN")

            console = client.get("/")
            self.assertEqual(console.status_code, 200)
            self.assertIn("Emotion-Assisted Emergency Voice Agent", console.text)
            self.assertIn("/ws/voice", console.text)

            fallback = client.post("/api/v1/exotel/fallback")
            self.assertEqual(fallback.status_code, 200)
            self.assertIn("<Dial>", fallback.text)
            self.assertIn(self.settings.hospital_fallback_phone, fallback.text)

    def test_browser_voice_ws_midcall_sms_gps_and_event_stream(self) -> None:
        with TestClient(self.app) as client:
            with client.websocket_connect("/ws/voice") as ws:
                ws.send_json(
                    {
                        "type": "start",
                        "call_id": "voice-call-1",
                        "caller_phone": "+919840099108",
                        "language": "ta-IN",
                        "sample_rate": 8000,
                    }
                )
                started = ws.receive_json()
                self.assertEqual(started["type"], "started")
                self.assertEqual(started["call_id"], "voice-call-1")
                self.assertLess(started["answer_latency_ms"], 1000.0)
                self.assertTrue(started["audio_b64"])

                # Caller speaks in high panic -> triggers HIGH_PANIC + SMS link + CRITICAL triage
                ws.send_json(
                    {
                        "type": "text_turn",
                        "text": "ஐயோ! ரத்தம் கொட்டுது! மூச்சு விடல!",
                        "profile": "panic",
                    }
                )
                reply1 = ws.receive_json()
                self.assertEqual(reply1["type"], "agent_reply")
                self.assertEqual(reply1["emotion_state"], "HIGH_PANIC")
                self.assertEqual(reply1["pace"], 0.85)
                self.assertIn("பதற்றப்படாதீங்க", reply1["text_spoken"])

                detail = client.get("/api/v1/sessions/voice-call-1").json()
                token = detail["triage"]["location_token"]
                self.assertIsNotNone(token)
                self.assertEqual(detail["triage"]["triage_severity"], "CRITICAL")

                # Verify GET /api/v1/location-link/{token} & Exotel SMS status receipt
                loc_meta = client.get(f"/api/v1/location-link/{token}")
                self.assertEqual(loc_meta.status_code, 200)
                self.assertEqual(loc_meta.json()["call_id"], "voice-call-1")

                sms_cb = client.post(
                    "/api/v1/webhooks/exotel/sms-status",
                    data={"SmsSid": "sms-123", "Status": "sent", "To": "+919840099108"},
                )
                self.assertEqual(sms_cb.status_code, 200)
                self.assertEqual(sms_cb.json()["delivery_status"], "sent")

                # SMS Geolocation Micro-Webpage loads (< 30 KB) and submits coordinates mid-call
                loc_page = client.get(f"/l/{token}")
                self.assertEqual(loc_page.status_code, 200)
                self.assertLess(len(loc_page.content), 30 * 1024)
                self.assertIn("Share Accident Location", loc_page.text)

                loc_post = client.post(
                    f"/api/v1/location-link/{token}",
                    json={
                        "lat": 13.0850,
                        "lng": 80.2101,
                        "accuracy": 7.5,
                        "source": "gps",
                        "address_text": "Anna Nagar 2nd Avenue, Chennai",
                    },
                )
                self.assertEqual(loc_post.status_code, 200)
                loc_data = loc_post.json()
                self.assertEqual(loc_data["status"], "dispatched")
                self.assertIsNotNone(loc_data["assigned_ambulance"])
                veh = loc_data["assigned_ambulance"]["vehicle_number"]

                # Active /ws/voice automatically receives the spoken ambulance ETA announcement!
                pushed_dispatch = ws.receive_json()
                self.assertEqual(pushed_dispatch["type"], "agent_reply")
                self.assertIn(veh, pushed_dispatch["text_spoken"])
                self.assertTrue(pushed_dispatch["audio_b64"])

                # Barge-in & silence check-in
                ws.send_json({"type": "barge_in"})
                clear_msg = ws.receive_json()
                self.assertEqual(clear_msg["type"], "clear")

                ws.send_json({"type": "silence_tick", "seconds": 4.2})
                shock_msg = ws.receive_json()
                self.assertEqual(shock_msg["emotion_state"], "SHOCK_SILENT")
                self.assertIn("நான் இங்க தான் இருக்கேன்", shock_msg["text_spoken"])

                ws.send_json({"type": "stop"})
                ended_msg = ws.receive_json()
                self.assertEqual(ended_msg["type"], "ended")

            # EventBus replay over /ws/events
            with client.websocket_connect("/ws/events?call_id=voice-call-1") as ev_ws:
                seen_types = set()
                for _ in range(25):
                    ev = ev_ws.receive_json()
                    seen_types.add(ev["event_type"])
                    if ev["event_type"] == "call.ended":
                        break
                self.assertIn("incident.created", seen_types)
                self.assertIn("sms.sent", seen_types)
                self.assertIn("incident.location_locked", seen_types)
                self.assertIn("ambulance.assigned", seen_types)
                self.assertIn("barge_in.detected", seen_types)
                self.assertIn("call.ended", seen_types)

    def test_exotel_ws_async_silence_skip_and_midcall_location_push(self) -> None:
        with TestClient(self.app) as client:
            with client.websocket_connect("/ws/exotel") as ws:
                ws.send_text(
                    json.dumps(
                        {
                            "event": "start",
                            "stream_sid": "exo-stream-1",
                            "start": {
                                "call_sid": "exo-call-1",
                                "from": "+919840012345",
                                "media_format": {"sample_rate": 8000},
                            },
                        }
                    )
                )
                first_frame = json.loads(ws.receive_text())
                self.assertEqual(first_frame["event"], "media")
                pcm_out = base64.b64decode(first_frame["media"]["payload"])
                self.assertEqual(len(pcm_out) % 320, 0)

                # Sending a panic speech chunk barges in (`clear`) after remaining greeting media chunks
                panic_pcm = synthesize_test_audio("panic", duration_s=0.3, sample_rate=8000)
                ws.send_text(
                    json.dumps(
                        {
                            "event": "media",
                            "stream_sid": "exo-stream-1",
                            "media": {"payload": base64.b64encode(panic_pcm).decode("ascii")},
                        }
                    )
                )
                seen_clear = False
                for _ in range(20):
                    msg = json.loads(ws.receive_text())
                    if msg["event"] == "clear":
                        seen_clear = True
                        break
                    self.assertEqual(msg["event"], "media")
                self.assertTrue(seen_clear, "Expected Exotel 'clear' frame on barge-in")

                # Flush panic window with 1.3s more audio (0.3 + 1.3 = 1.6s window) so buffer empties cleanly
                panic_tail = synthesize_test_audio("panic", duration_s=1.3, sample_rate=8000)
                ws.send_text(
                    json.dumps(
                        {
                            "event": "media",
                            "stream_sid": "exo-stream-1",
                            "media": {"payload": base64.b64encode(panic_tail).decode("ascii")},
                        }
                    )
                )
                # Receive the panic reply media frame(s) before testing pure silence
                first_panic_reply = json.loads(ws.receive_text())
                self.assertEqual(first_panic_reply["event"], "media")

                # Pure silent audio window (>1.6s) should NOT trigger spurious agent reply
                before_count = len(client.get("/api/v1/sessions/exo-call-1").json()["transcript"])
                silent_pcm = synthesize_test_audio("silent", duration_s=1.8, sample_rate=8000)
                ws.send_text(
                    json.dumps(
                        {
                            "event": "media",
                            "stream_sid": "exo-stream-1",
                            "media": {"payload": base64.b64encode(silent_pcm).decode("ascii")},
                        }
                    )
                )

                # Trigger legacy location webhook mid-call -> pushes media frames onto /ws/exotel
                resp = client.post(
                    "/webhooks/location-received",
                    json={
                        "call_id": "exo-call-1",
                        "lat": 13.0604,
                        "lng": 80.2496,
                        "accuracy_m": 6.0,
                        "address_text": "Nungambakkam High Road",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                dispatch_frame = json.loads(ws.receive_text())
                self.assertEqual(dispatch_frame["event"], "media")

                after_detail = client.get("/api/v1/sessions/exo-call-1").json()
                # Only SYSTEM + AGENT dispatch entries added; pure silent PCM added 0 turns
                self.assertEqual(len(after_detail["transcript"]), before_count + 2)

                ws.send_text(json.dumps({"event": "stop", "stream_sid": "exo-stream-1"}))


if __name__ == "__main__":
    unittest.main()
