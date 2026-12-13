"""Integration test for voice-orchestrator <-> dispatch-api bidirectional sync."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

_ORCH_DIR = Path(__file__).resolve().parents[1]
_DISPATCH_DIR = _ORCH_DIR.parent / "dispatch-api"


class TestDispatchIntegration(unittest.TestCase):
    def test_dispatch_notify_callback_updates_live_voice_session(self) -> None:
        sys.path.insert(0, str(_ORCH_DIR))
        from app.config import Settings as VoiceSettings
        from app.main import create_app as create_voice_app

        voice_app = create_voice_app(VoiceSettings(enable_live_llm=False))

        with TestClient(voice_app) as client:
            with client.websocket_connect("/ws/voice") as ws:
                ws.send_json(
                    {
                        "type": "start",
                        "call_id": "sync-call-1",
                        "caller_phone": "+919840099108",
                        "language": "ta-IN",
                        "sample_rate": 8000,
                    }
                )
                started = ws.receive_json()
                self.assertEqual(started["type"], "started")

                # Simulate dispatch-api calling back once a driver accepts the 15s offer
                notify = client.post(
                    "/api/v1/sessions/sync-call-1/dispatch-notify",
                    json={
                        "incident_id": "inc-1",
                        "call_sid": "sync-call-1",
                        "offer_id": "offer-1",
                        "ambulance_id": "22222222-2222-2222-2222-222222222101",
                        "vehicle_number": "TN-01-EM-1081",
                        "ambulance_type": "ALS",
                        "driver_name": "Karthik R",
                        "driver_phone": "+919840011001",
                        "distance_meters": 1800.0,
                        "eta_seconds": 240,
                        "eta_minutes": 4,
                    },
                )
                self.assertEqual(notify.status_code, 200)
                self.assertEqual(notify.json()["status"], "notified")

                # Live caller WS immediately receives spoken confirmation + TTS PCM
                pushed = ws.receive_json()
                self.assertEqual(pushed["type"], "agent_reply")
                self.assertIn("TN-01-EM-1081", pushed["text_spoken"])
                self.assertTrue(pushed["audio_b64"])

                detail = client.get("/api/v1/sessions/sync-call-1").json()
                self.assertEqual(detail["triage"]["assigned_ambulance"]["vehicle_number"], "TN-01-EM-1081")
                self.assertEqual(detail["triage"]["status"], "AMBULANCE_EN_ROUTE")

    def test_voice_orchestrator_forwards_incident_and_location_to_dispatch_api(self) -> None:
        # Import dispatch-api in an isolated way using importlib/sys.path
        import importlib

        # Load dispatch-api app first while clearing cached 'app' package afterwards
        for mod_name in list(sys.modules):
            if mod_name == "app" or mod_name.startswith("app."):
                sys.modules.pop(mod_name, None)

        sys.path.insert(0, str(_DISPATCH_DIR))
        dispatch_config_mod = importlib.import_module("app.config")
        dispatch_main_mod = importlib.import_module("app.main")
        dispatch_app = dispatch_main_mod.create_app(
            dispatch_config_mod.Settings(offer_timeout_seconds=0.5, seed_demo_fleet=True)
        )

        # Clear 'app' modules so voice-orchestrator loads its own 'app.*'
        for mod_name in list(sys.modules):
            if mod_name == "app" or mod_name.startswith("app."):
                sys.modules.pop(mod_name, None)
        sys.path.remove(str(_DISPATCH_DIR))
        if str(_ORCH_DIR) not in sys.path:
            sys.path.insert(0, str(_ORCH_DIR))

        from app.adapters.dispatch_client import DispatchApiClient
        from app.config import Settings as VoiceSettings
        from app.orchestrator import VoiceOrchestrator

        async def _run() -> None:
            transport = httpx.ASGITransport(app=dispatch_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://dispatch.local") as async_http:
                v_settings = VoiceSettings(
                    dispatch_api_url="http://dispatch.local",
                    enable_live_llm=False,
                )
                orch = VoiceOrchestrator(v_settings)
                orch.dispatch_client = DispatchApiClient(v_settings, client=async_http)

                session, _ = await orch.async_start_call(
                    call_id="bridge-call-1",
                    caller_phone="+919840055555",
                    language="ta-IN",
                )
                await orch.async_process_caller_turn(
                    session.call_id,
                    transcript_text="ரத்தம் கொட்டுது! உதவி வேணும்!",
                )
                if orch._bg_sync_tasks:
                    await asyncio.gather(*list(orch._bg_sync_tasks), return_exceptions=True)

                inc_resp = await async_http.get("/api/v1/incidents/bridge-call-1")
                self.assertEqual(inc_resp.status_code, 200)
                inc_data = inc_resp.json()
                self.assertEqual(inc_data["incident"]["triage_severity"], "CRITICAL")
                self.assertGreaterEqual(len(inc_data["transcripts"]), 2)

                loc_outcome = await orch.async_handle_location_webhook(
                    token_or_call_id=session.triage.location_token or session.call_id,
                    lat=13.0827,
                    lng=80.2707,
                    accuracy_m=5.0,
                    address_text="Chennai Central",
                )
                self.assertIn("லொகேஷன் கிடைச்சிடுச்சு", loc_outcome.reply.text_spoken)

                inc_after = (await async_http.get("/api/v1/incidents/bridge-call-1")).json()["incident"]
                self.assertEqual(inc_after["location_status"], "RECEIVED")
                self.assertAlmostEqual(inc_after["lat"], 13.0827, places=3)

                await orch.aclose()
                await dispatch_app.state.container.allocator.aclose()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
