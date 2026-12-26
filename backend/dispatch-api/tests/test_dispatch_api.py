"""End-to-end ASGI tests for dispatch-api REST routes and Hospital/Driver WebSocket hubs."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

_DISPATCH_DIR = Path(__file__).resolve().parents[1]
if str(_DISPATCH_DIR) not in sys.path:
    sys.path.insert(0, str(_DISPATCH_DIR))

from app.config import Settings
from app.main import create_app
from tests.fakes import FakeETA, InMemoryDispatchRepository, InMemoryLockAndTokenStore


class TestDispatchAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(
            offer_timeout_seconds=1.0,
            max_dispatch_attempts=3,
            auth_secret="a" * 32,
            service_key="s" * 32,
        )
        self.app = create_app(
            self.settings,
            repo=InMemoryDispatchRepository(),
            locks=InMemoryLockAndTokenStore(),
            eta=FakeETA(self.settings),
        )

    def test_health_and_seeded_fleet(self) -> None:
        with TestClient(self.app, headers={"X-Service-Key": "s" * 32}) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 200)
            data = health.json()
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["hospitals"], 1)
            self.assertEqual(data["ambulances"], 4)

            hospitals = client.get("/api/v1/hospitals").json()["hospitals"]
            self.assertEqual(len(hospitals), 1)
            ambulances = client.get("/api/v1/ambulances").json()["ambulances"]
            self.assertEqual(len(ambulances), 4)

    def test_full_emergency_dispatch_lifecycle_and_websockets(self) -> None:
        with TestClient(self.app, headers={"X-Service-Key": "s" * 32}) as client:
            hospital_id = "11111111-1111-1111-1111-111111111101"
            driver_amb_id = "22222222-2222-2222-2222-222222222101"

            with client.websocket_connect(f"/ws/hospital/{hospital_id}") as hosp_ws:
                snap = hosp_ws.receive_json()
                self.assertEqual(snap["event_type"], "hospital.snapshot")
                self.assertEqual(len(snap["payload"]["ambulances"]), 4)

                with client.websocket_connect(f"/ws/driver/{driver_amb_id}") as drv_ws:
                    connected = drv_ws.receive_json()
                    self.assertEqual(connected["event_type"], "driver.connected")

                    # 1. Voice orchestrator creates incident & issues token
                    created = client.post(
                        "/api/v1/incidents",
                        json={
                            "exotel_call_sid": "exo-live-901",
                            "caller_phone": "+919840099108",
                            "detected_language": "ta-IN",
                            "emotion_state": "HIGH_PANIC",
                            "emotion_score": 0.91,
                        },
                    )
                    self.assertEqual(created.status_code, 200)
                    inc_id = created.json()["incident"]["id"]
                    ev_created = hosp_ws.receive_json()
                    self.assertEqual(ev_created["event_type"], "incident.created")

                    tok_resp = client.post(f"/api/v1/incidents/{inc_id}/token", json={})
                    self.assertEqual(tok_resp.status_code, 200)
                    token = tok_resp.json()["token"]

                    # 2. Triage & transcript updates stream to hospital WS
                    client.patch(
                        f"/api/v1/incidents/{inc_id}/triage",
                        json={
                            "triage_severity": "CRITICAL",
                            "patient_count": 1,
                            "consciousness_status": "CONSCIOUS",
                            "breathing_status": "BREATHING",
                            "bleeding_status": "HEAVY",
                            "suspected_injuries": ["HEAD_TRAUMA"],
                            "hospital_prep_requirements": ["Trauma Bay 1", "Ask blood bank for O negative"],
                        },
                    )
                    ev_triage = hosp_ws.receive_json()
                    self.assertEqual(ev_triage["event_type"], "incident.triage_updated")

                    client.post(
                        f"/api/v1/incidents/{inc_id}/transcripts",
                        json={
                            "speaker": "CALLER",
                            "language": "ta-IN",
                            "text_original": "தலையில் அடிபட்டு ரத்தம் கொட்டுது!",
                            "text_english": "Head injury and heavy bleeding!",
                            "emotion_label": "HIGH_PANIC",
                        },
                    )
                    ev_tr = hosp_ws.receive_json()
                    self.assertEqual(ev_tr["event_type"], "transcript.delta")

                    # 3. Caller taps SMS link -> submits GPS -> driver receives 15s offer on WS
                    loc_meta = client.get(f"/api/v1/location-link/{token}")
                    self.assertEqual(loc_meta.status_code, 200)
                    self.assertEqual(loc_meta.json()["incident_id"], inc_id)

                    loc_submit = client.post(
                        f"/api/v1/location-link/{token}",
                        json={
                            "lat": 13.0829,
                            "lng": 80.2709,
                            "accuracy": 6.5,
                            "source": "gps",
                            "address_text": "Chennai Central Station Gate 2",
                        },
                    )
                    self.assertEqual(loc_submit.status_code, 200)

                    # Hospital sees location_locked & dispatch.offer_created
                    seen_hosp_events = []
                    for _ in range(2):
                        seen_hosp_events.append(hosp_ws.receive_json()["event_type"])
                    self.assertIn("incident.location_locked", seen_hosp_events)
                    self.assertIn("dispatch.offer_created", seen_hosp_events)

                    # Driver receives dispatch.offer & accepts via REST
                    drv_offer = drv_ws.receive_json()
                    self.assertEqual(drv_offer["event_type"], "dispatch.offer")
                    offer_id = drv_offer["payload"]["offer_id"]

                    acc = client.post(
                        f"/api/v1/driver/dispatch/{offer_id}/respond",
                        json={"ambulance_id": driver_amb_id, "decision": "ACCEPT"},
                    )
                    self.assertEqual(acc.status_code, 200)
                    self.assertEqual(acc.json()["offer"]["offer_status"], "ACCEPTED")

                    ev_assigned = hosp_ws.receive_json()
                    self.assertEqual(ev_assigned["event_type"], "ambulance.assigned")
                    self.assertEqual(ev_assigned["payload"]["ambulance_id"], driver_amb_id)

                    # 4. Driver sends live GPS heartbeat over WS & hospital prep checklist updates
                    drv_ws.send_json({"type": "location", "lat": 13.0835, "lng": 80.2712, "speed_kmh": 42.0})
                    ev_tick = hosp_ws.receive_json()
                    self.assertEqual(ev_tick["event_type"], "ambulance.location_tick")

                    prep = client.post(
                        f"/api/v1/incidents/{inc_id}/prep-status",
                        json={"bed_assigned": True, "trauma_team_notified": True},
                    )
                    self.assertEqual(prep.status_code, 200)
                    self.assertTrue(prep.json()["incident"]["prep_checklist"]["bed_assigned"])
                    ev_prep = hosp_ws.receive_json()
                    self.assertEqual(ev_prep["event_type"], "incident.prep_updated")

                    # 5. Driver progresses trip lifecycle -> HANDED_OVER frees ambulance & revokes geo token
                    for step in ("ARRIVED_AT_SCENE", "PATIENT_ONBOARD", "HANDED_OVER"):
                        tr = client.post(
                            "/api/v1/driver/trip-status",
                            json={"ambulance_id": driver_amb_id, "trip_status": step},
                        )
                        self.assertEqual(tr.status_code, 200)
                        ev_trip = hosp_ws.receive_json()
                        self.assertEqual(ev_trip["event_type"], "trip.status_updated")

                    detail = client.get(f"/api/v1/incidents/{inc_id}").json()
                    self.assertEqual(detail["incident"]["status"], "HANDED_OVER")
                    self.assertEqual(detail["assigned_ambulance"]["status"], "AVAILABLE")

            # 6. Manual override reassign endpoint
            inc2 = client.post(
                "/api/v1/incidents",
                json={"exotel_call_sid": "exo-live-902", "caller_phone": "+919840099109"},
            ).json()["incident"]
            reassigned = client.post(
                f"/api/v1/incidents/{inc2['id']}/reassign",
                json={"ambulance_id": "22222222-2222-2222-2222-222222222103", "reason": "er_director_override"},
            )
            self.assertEqual(reassigned.status_code, 200)
            self.assertEqual(
                reassigned.json()["incident"]["assigned_ambulance_id"],
                "22222222-2222-2222-2222-222222222103",
            )


if __name__ == "__main__":
    unittest.main()
