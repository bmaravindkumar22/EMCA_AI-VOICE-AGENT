"""SMS Geolocation link resolution, coordinate submission, and Exotel SMS status webhooks."""

from __future__ import annotations

import json
import urllib.parse
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.dependencies import DispatchContainer, get_container
from app.models.schemas import LocationStatus, LocationSubmitRequest
from app.services.tracking import tracking_view

router = APIRouter(prefix="/api/v1", tags=["location"])


@router.post("/webhooks/exotel/sms-status")
async def exotel_sms_status(
    request: Request,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    """Receive Exotel SMS delivery receipt callback (form-urlencoded or JSON)."""
    ctype = request.headers.get("content-type", "")
    raw_body = (await request.body()).decode("utf-8", errors="replace")
    if "application/json" in ctype:
        payload = dict(json.loads(raw_body)) if raw_body.strip() else {}
    else:
        parsed = urllib.parse.parse_qs(raw_body, keep_blank_values=True)
        payload = {k: v[0] if v else "" for k, v in parsed.items()}

    sms_sid = str(payload.get("SmsSid") or payload.get("Sid") or "")
    status = str(payload.get("Status") or "unknown")
    to_phone = str(payload.get("To") or "")

    if to_phone:
        incidents = await c.repo.list_incidents()
        for inc in incidents:
            if inc.caller_phone.endswith(to_phone[-10:]):
                await c.ws_hub.broadcast_hospital(
                    inc.hospital_id,
                    "sms.delivery_receipt",
                    {
                        "incident_id": inc.id,
                        "call_sid": inc.exotel_call_sid,
                        "sms_sid": sms_sid,
                        "status": status,
                        "to": to_phone,
                    },
                )
                break

    return {"status": "received", "sms_sid": sms_sid, "delivery_status": status}


@router.get("/location-link/{token}")
async def get_location_link(
    token: str,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    token_meta = await c.geo_tokens.resolve_token(token)
    incident = await c.repo.get_incident_by_token(token)
    if incident is None and token_meta and token_meta.get("incident_id"):
        incident = await c.repo.get_incident(str(token_meta["incident_id"]))
    if incident is None:
        raise HTTPException(status_code=404, detail="Unknown or expired location token")

    assigned_amb = (
        await c.repo.get_ambulance(incident.assigned_ambulance_id)
        if incident.assigned_ambulance_id
        else None
    )
    return {
        "valid": True,
        "incident_id": incident.id,
        "call_sid": incident.exotel_call_sid,
        "language": incident.detected_language,
        "location_status": incident.location_status.value,
        "address_text": incident.address_text or "",
        "latitude": incident.lat,
        "longitude": incident.lng,
        "assigned_ambulance": assigned_amb.model_dump(mode="json", exclude={"fcm_token"}) if assigned_amb else None,
        "estimated_eta_seconds": incident.estimated_eta_seconds,
        "tracking": await tracking_view(c, incident),
    }


@router.post("/location-link/{token}")
async def submit_location_link(
    token: str,
    body: LocationSubmitRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    token_meta = await c.geo_tokens.resolve_token(token)
    incident = await c.repo.get_incident_by_token(token)
    if incident is None and token_meta and token_meta.get("incident_id"):
        incident = await c.repo.get_incident(str(token_meta["incident_id"]))
    if incident is None:
        incident = await c.repo.get_incident(token)
    if incident is None:
        raise HTTPException(status_code=404, detail="Unknown or expired location token")

    accuracy_m = body.accuracy_m if body.accuracy_m is not None else (body.accuracy if body.accuracy is not None else 10.0)
    address_text = body.address_text.strip() or body.landmark_note.strip() or "GPS Pin Location"
    loc_status = LocationStatus.MANUAL if body.source.lower() == "manual" else LocationStatus.RECEIVED

    updated = await c.repo.set_incident_location(
        incident_id=incident.id,
        lat=body.lat,
        lng=body.lng,
        accuracy_m=accuracy_m,
        address_text=address_text,
        location_status=loc_status,
    )
    active_inc = updated or incident

    await c.ws_hub.broadcast_hospital(
        active_inc.hospital_id,
        "incident.location_locked",
        {
            "incident_id": active_inc.id,
            "call_sid": active_inc.exotel_call_sid,
            "lat": active_inc.lat,
            "lng": active_inc.lng,
            "accuracy_m": active_inc.location_accuracy_m,
            "address_text": active_inc.address_text or address_text,
            "location_status": active_inc.location_status.value,
            "source": body.source,
        },
    )

    if body.wait_for_dispatch:
        res = await c.allocator.allocate_for_incident(active_inc.id)
        return {
            "status": res.status,
            "incident": res.incident.model_dump(mode="json"),
            "assigned_ambulance": res.ambulance.model_dump(mode="json") if res.ambulance else None,
            "offer": res.offer.model_dump(mode="json") if res.offer else None,
            "attempts": [o.model_dump(mode="json") for o in res.attempts],
        }

    c.allocator.start_allocation_background(active_inc.id)
    assigned_amb = (
        await c.repo.get_ambulance(active_inc.assigned_ambulance_id)
        if active_inc.assigned_ambulance_id
        else None
    )
    return {
        "status": "DISPATCHING",
        "incident": active_inc.model_dump(mode="json"),
        "assigned_ambulance": assigned_amb.model_dump(mode="json") if assigned_amb else None,
    }
