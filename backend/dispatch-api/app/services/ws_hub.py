"""Real-time WebSocket connection hubs for Hospital Desktop Dashboards and Driver Mobile Apps."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


class DispatchWebSocketHub:
    """Manages active Hospital Dashboard and Ambulance Driver WebSocket connections."""

    def __init__(self) -> None:
        self._hospital_sockets: dict[str, set[WebSocket]] = {}
        self._driver_sockets: dict[str, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def register_hospital(self, hospital_id: str, ws: WebSocket) -> None:
        async with self._lock:
            self._hospital_sockets.setdefault(hospital_id, set()).add(ws)

    async def unregister_hospital(self, hospital_id: str, ws: WebSocket) -> None:
        async with self._lock:
            conns = self._hospital_sockets.get(hospital_id)
            if conns is not None:
                conns.discard(ws)
                if not conns:
                    self._hospital_sockets.pop(hospital_id, None)

    async def register_driver(self, ambulance_id: str, ws: WebSocket) -> None:
        async with self._lock:
            self._driver_sockets.setdefault(ambulance_id, set()).add(ws)

    async def unregister_driver(self, ambulance_id: str, ws: WebSocket) -> None:
        async with self._lock:
            conns = self._driver_sockets.get(ambulance_id)
            if conns is not None:
                conns.discard(ws)
                if not conns:
                    self._driver_sockets.pop(ambulance_id, None)

    async def broadcast_hospital(
        self,
        hospital_id: str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        """Broadcast a structured event to matching hospital subscribers and '*' wildcard subscribers."""
        message = {
            "event_type": event_type,
            "hospital_id": hospital_id or "all",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        async with self._lock:
            targets: list[tuple[str, WebSocket]] = []
            keys = {"*", "all"}
            if hospital_id:
                keys.add(hospital_id)
            for key in keys:
                for ws in self._hospital_sockets.get(key, ()):
                    targets.append((key, ws))

        sent = 0
        dead: list[tuple[str, WebSocket]] = []
        for key, ws in targets:
            try:
                await ws.send_json(message)
                sent += 1
            except Exception:
                dead.append((key, ws))

        for key, ws in dead:
            await self.unregister_hospital(key, ws)
        return sent

    async def send_to_driver(
        self,
        ambulance_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> int:
        """Push an event (such as a 15-second SOS dispatch offer) to connected driver app sockets."""
        message = {
            "event_type": event_type,
            "ambulance_id": ambulance_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        async with self._lock:
            sockets = list(self._driver_sockets.get(ambulance_id, ()))

        sent = 0
        dead: list[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(message)
                sent += 1
            except Exception:
                dead.append(ws)

        for ws in dead:
            await self.unregister_driver(ambulance_id, ws)
        return sent
