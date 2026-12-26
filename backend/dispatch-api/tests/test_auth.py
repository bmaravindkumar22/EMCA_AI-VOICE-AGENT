"""Who can reach what on dispatch-api."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.config import Settings
from app.main import create_app
from tests.fakes import FakeETA, InMemoryDispatchRepository, InMemoryLockAndTokenStore

OWN = "22222222-2222-2222-2222-222222222101"
OTHER = "22222222-2222-2222-2222-222222222102"


class TestAccess(unittest.TestCase):
    def setUp(self) -> None:
        auth._failures.clear()
        settings = Settings(auth_secret="a" * 32, service_key="s" * 32)
        self.repo = InMemoryDispatchRepository()
        asyncio.run(self.repo.save_user("desk", auth.hash_password("desk-password"), "staff", None))
        asyncio.run(self.repo.save_user("kumar", auth.hash_password("kumar-password"), "driver", OWN))
        self.client = TestClient(create_app(settings, self.repo, InMemoryLockAndTokenStore(), FakeETA(settings)))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def token(self, name: str) -> str:
        res = self.client.post("/api/v1/auth/login", json={"username": name, "password": f"{name}-password"})
        return res.json()["token"]

    def test_nothing_is_open_without_signing_in(self) -> None:
        for path in ("/api/v1/incidents", "/api/v1/ambulances", "/api/v1/auth/me"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect("/ws/hospital/all") as ws:
                ws.receive_json()

    def test_driver_web_page_loads_but_its_data_does_not(self) -> None:
        for path in ("/driver/", "/driver/app.js"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/driver/../api/v1/incidents").status_code, 401)

    def test_driver_is_limited_to_their_own_ambulance(self) -> None:
        token = self.token("kumar")
        head = {"Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get("/api/v1/incidents", headers=head).status_code, 403)
        body = {"ambulance_id": OTHER, "status": "AVAILABLE"}
        self.assertEqual(self.client.post("/api/v1/driver/status", json=body, headers=head).status_code, 403)
        body["ambulance_id"] = OWN
        self.assertEqual(self.client.post("/api/v1/driver/status", json=body, headers=head).status_code, 200)
        with self.client.websocket_connect(f"/ws/driver/{OWN}", subprotocols=["bearer", token]) as ws:
            self.assertEqual(ws.receive_json()["event_type"], "driver.connected")
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(f"/ws/driver/{OTHER}", subprotocols=["bearer", token]) as ws:
                ws.receive_json()

    def test_removed_user_and_password_guessing(self) -> None:
        head = {"Authorization": f"Bearer {self.token('desk')}"}
        self.assertEqual(self.client.get("/api/v1/incidents", headers=head).status_code, 200)
        asyncio.run(self.repo.delete_user("desk"))
        self.assertEqual(self.client.get("/api/v1/incidents", headers=head).status_code, 401)
        wrong = {"username": "kumar", "password": "nope"}
        codes = [self.client.post("/api/v1/auth/login", json=wrong).status_code for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])


if __name__ == "__main__":
    unittest.main()
