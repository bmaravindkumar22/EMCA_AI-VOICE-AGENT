"""WebSocket channels for Hospital Command Dashboard and Ambulance Driver Mobile App."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.dependencies import get_ws_container
from app.models.schemas import AmbulanceStatus, IncidentStatus

logger = logging.getLogger(__name__)

router = APIRouter(tags=["websockets"])


@router.websocket("/ws/hospital/{hospital_id}")
async def hospital_websocket(websocket: WebSocket, hospital_id: str) -> None:
    """Real-time Hospital Command Dashboard WebSocket channel."""
    c = get_ws_container(websocket)
    await websocket.accept()
    await c.ws_hub.register_hospital(hospital_id, websocket)
    try:
        hospitals = await c.repo.list_hospitals()
        ambulances = await c.repo.list_ambulances()
        incidents = await c.repo.list_incidents()

        if hospital_id not in {"*", "all"}:
            filtered_incidents = [i for i in incidents if not i.hospital_id or i.hospital_id == hospital_id]
            filtered_ambulances = [a for a in ambulances if not a.hospital_id or a.hospital_id == hospital_id]
        else:
            filtered_incidents = incidents
            filtered_ambulances = ambulances

        transcripts_by_inc: dict[str, list[dict[str, Any]]] = {}
        for inc in filtered_incidents[:20]:
            entries = await c.repo.list_transcripts(inc.id)
            transcripts_by_inc[inc.id] = [e.model_dump(mode="json") for e in entries]

        await websocket.send_json(
            {
                "event_type": "hospital.snapshot",
                "hospital_id": hospital_id,
                "payload": {
                    "hospitals": [h.model_dump(mode="json") for h in hospitals],
                    "ambulances": [a.model_dump(mode="json") for a in filtered_ambulances],
                    "incidents": [i.model_dump(mode="json") for i in filtered_incidents],
                    "transcripts": transcripts_by_inc,
                },
            }
        )

        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("type") == "ping":
                await websocket.send_json({"event_type": "pong"})
    except WebSocketDisconnect:
        pass
    finally:
        await c.ws_hub.unregister_hospital(hospital_id, websocket)


@router.websocket("/ws/driver/{ambulance_id}")
async def driver_websocket(websocket: WebSocket, ambulance_id: str) -> None:
    """Bidirectional Ambulance Driver channel: GPS heartbeats upstream, 15s SOS offers downstream."""
    c = get_ws_container(websocket)
    await websocket.accept()
    await c.ws_hub.register_driver(ambulance_id, websocket)
    try:
        amb = await c.repo.get_ambulance(ambulance_id)
        incidents = await c.repo.list_incidents()
        active_inc = next(
            (
                i
                for i in incidents
                if i.assigned_ambulance_id == ambulance_id
                and i.status not in {IncidentStatus.HANDED_OVER, IncidentStatus.CANCELLED}
            ),
            None,
        )
        await websocket.send_json(
            {
                "event_type": "driver.connected",
                "ambulance_id": ambulance_id,
                "payload": {
                    "ambulance": amb.model_dump(mode="json") if amb else None,
                    "active_incident": active_inc.model_dump(mode="json") if active_inc else None,
                },
            }
        )

        offer = c.allocator.open_offer(ambulance_id)
        if offer:
            await websocket.send_json({"event_type": "dispatch.offer", "ambulance_id": ambulance_id, "payload": offer})

        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue

            mtype = str(msg.get("type") or "").lower()
            if mtype == "ping":
                await websocket.send_json({"event_type": "pong", "ambulance_id": ambulance_id})
            elif mtype in {"location", "heartbeat"}:
                lat = msg.get("lat")
                lng = msg.get("lng")
                if lat is not None and lng is not None:
                    updated = await c.repo.update_ambulance_location(
                        ambulance_id=ambulance_id,
                        lat=float(lat),
                        lng=float(lng),
                        heading=float(msg.get("heading") or 0.0),
                        speed_kmh=float(msg.get("speed_kmh") or 0.0),
                    )
                    if updated is not None:
                        await c.ws_hub.broadcast_hospital(
                            updated.hospital_id,
                            "ambulance.location_tick",
                            {
                                "ambulance_id": updated.id,
                                "vehicle_number": updated.vehicle_number,
                                "status": updated.status.value,
                                "lat": updated.lat,
                                "lng": updated.lng,
                                "heading": updated.heading,
                                "speed_kmh": updated.speed_kmh,
                            },
                        )
            elif mtype == "status":
                raw_status = str(msg.get("status") or "").upper()
                try:
                    st = AmbulanceStatus(raw_status)
                except ValueError:
                    continue
                updated = await c.repo.update_ambulance_status(
                    ambulance_id,
                    st,
                    lat=float(msg["lat"]) if msg.get("lat") is not None else None,
                    lng=float(msg["lng"]) if msg.get("lng") is not None else None,
                )
                if updated is not None:
                    await c.ws_hub.broadcast_hospital(
                        updated.hospital_id,
                        "ambulance.status_updated",
                        updated.model_dump(mode="json"),
                    )
            elif mtype == "offer_response":
                offer_id = str(msg.get("offer_id") or "")
                decision = str(msg.get("decision") or "")
                if offer_id and decision:
                    try:
                        await c.allocator.respond_to_offer(
                            offer_id=offer_id,
                            ambulance_id=ambulance_id,
                            decision=decision,
                        )
                    except Exception as exc:
                        await websocket.send_json(
                            {
                                "event_type": "dispatch.error",
                                "ambulance_id": ambulance_id,
                                "payload": {"detail": str(exc)},
                            }
                        )
    except WebSocketDisconnect:
        pass
    finally:
        await c.ws_hub.unregister_driver(ambulance_id, websocket)
