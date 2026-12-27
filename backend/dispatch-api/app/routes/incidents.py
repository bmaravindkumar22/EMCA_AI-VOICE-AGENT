"""Hospital, Fleet, Incident, Triage, Prep Checklist, and Reassignment REST routes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.dependencies import DispatchContainer, get_container
from app.models.schemas import (
    LocationStatus,
    IncidentCreateRequest,
    IncidentTriagePatch,
    PrepStatusRequest,
    ReassignRequest,
    TranscriptCreateRequest,
)
from app.services.geocode import GeocodeError, Geocoder
from app.services.tracking import tracking_view

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["incidents"])


class TokenIssueRequest(BaseModel):
    token: str | None = None


@router.get("/hospitals")
async def list_hospitals(c: DispatchContainer = Depends(get_container)) -> dict[str, Any]:
    hospitals = await c.repo.list_hospitals()
    return {"hospitals": [h.model_dump(mode="json") for h in hospitals]}


@router.get("/ambulances")
async def list_ambulances(c: DispatchContainer = Depends(get_container)) -> dict[str, Any]:
    ambulances = await c.repo.list_ambulances()
    return {"ambulances": [a.model_dump(mode="json") for a in ambulances]}


@router.get("/incidents")
async def list_incidents(
    status: str | None = Query(default=None),
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incidents = await c.repo.list_incidents(status=status)
    return {"incidents": [inc.model_dump(mode="json") for inc in incidents]}


@router.post("/incidents")
async def create_incident(
    body: IncidentCreateRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.create_incident(body)
    if body.location_token:
        await c.locks.set_geo_token(
            body.location_token,
            {"incident_id": incident.id, "call_sid": incident.exotel_call_sid},
            ttl_seconds=c.settings.geo_token_ttl_seconds,
        )
    inc_dict = incident.model_dump(mode="json")
    await c.ws_hub.broadcast_hospital(incident.hospital_id, "incident.created", inc_dict)
    return {"incident": inc_dict}


@router.get("/incidents/{incident_id}")
async def get_incident_detail(
    incident_id: str,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    transcripts = await c.repo.list_transcripts(incident.id)
    offers = await c.repo.list_offers_for_incident(incident.id)
    assigned_amb = (
        await c.repo.get_ambulance(incident.assigned_ambulance_id)
        if incident.assigned_ambulance_id
        else None
    )
    hospital = await c.repo.get_hospital(incident.hospital_id) if incident.hospital_id else None
    return {
        "incident": incident.model_dump(mode="json"),
        "transcripts": [t.model_dump(mode="json") for t in transcripts],
        "offers": [o.model_dump(mode="json") for o in offers],
        "assigned_ambulance": assigned_amb.model_dump(mode="json") if assigned_amb else None,
        "hospital": hospital.model_dump(mode="json") if hospital else None,
    }


class LandmarkRequest(BaseModel):
    landmark: str = ""
    area: str = ""  # the locality in its map spelling; speech often spells it differently


@router.post("/incidents/{incident_id}/locate")
async def locate_by_landmark(
    incident_id: str,
    body: LandmarkRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    """Place the incident from what the caller said, then send the nearest ambulance."""
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")
    if incident.lat is not None:
        return {"found": True, "name": incident.address_text, "lat": incident.lat, "lng": incident.lng}
    # A call with no position yet has no hospital, so search around the one on record.
    hospital = await c.repo.get_hospital(incident.hospital_id) if incident.hospital_id else None
    hospital = hospital or next(iter(await c.repo.list_hospitals()), None)
    if hospital is None:
        raise HTTPException(status_code=409, detail="No hospital is set up to search around")
    try:
        geocoder = Geocoder(c.settings.geocoder_url)
        search = geocoder.best_guess if c.settings.auto_accept_seconds > 0 else geocoder.locate
        place = await search(body.landmark, body.area, hospital.lat, hospital.lng)
        logger.warning("Place search landmark=%r area=%r -> %s", body.landmark, body.area, place and place.name)
    except GeocodeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if place is None:
        return {"found": False}

    label = f"{place.name} ({'from what the caller said' if place.precise else 'area only, confirm the spot'})"
    updated = await c.repo.set_incident_location(
        incident_id=incident.id, lat=place.lat, lng=place.lng, accuracy_m=200.0 if place.precise else 1500.0,
        address_text=label, location_status=LocationStatus.MANUAL,
    ) or incident
    await c.ws_hub.broadcast_hospital(
        updated.hospital_id,
        "incident.location_locked",
        {"incident_id": updated.id, "call_sid": updated.exotel_call_sid, "lat": place.lat, "lng": place.lng,
         "accuracy_m": updated.location_accuracy_m, "address_text": label, "location_status": "MANUAL",
         "source": "landmark"},
    )
    c.allocator.start_allocation_background(updated.id)
    return {"found": True, "name": place.name, "precise": place.precise, "lat": place.lat, "lng": place.lng}


@router.get("/incidents/{incident_id}/tracking")
async def get_incident_tracking(
    incident_id: str,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")
    return await tracking_view(c, incident)


@router.patch("/incidents/{incident_id}/triage")
async def patch_incident_triage(
    incident_id: str,
    patch: IncidentTriagePatch,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    prev = await c.repo.get_incident(incident_id)
    if prev is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    updated = await c.repo.update_incident_triage(incident_id, patch)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    payload = updated.model_dump(mode="json")
    if patch.emotion_state is not None or patch.emotion_score is not None:
        await c.ws_hub.broadcast_hospital(
            updated.hospital_id,
            "incident.emotion_updated",
            {
                "incident_id": updated.id,
                "call_sid": updated.exotel_call_sid,
                "emotion_state": updated.emotion_state,
                "emotion_score": updated.emotion_score,
            },
        )
    await c.ws_hub.broadcast_hospital(updated.hospital_id, "incident.triage_updated", payload)
    return {"incident": payload}


@router.post("/incidents/{incident_id}/token")
async def issue_incident_token(
    incident_id: str,
    body: TokenIssueRequest | None = None,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    if body and body.token:
        token = body.token.strip()
        await c.locks.set_geo_token(
            token,
            {"incident_id": incident.id, "call_sid": incident.exotel_call_sid},
            ttl_seconds=c.settings.geo_token_ttl_seconds,
        )
        location_url = f"{c.settings.public_base_url.rstrip('/')}/l/{token}"
    else:
        token, location_url = await c.geo_tokens.issue_token(incident.id, incident.exotel_call_sid)

    updated = await c.repo.set_incident_token(incident.id, token)
    return {
        "incident_id": incident.id,
        "token": token,
        "location_url": location_url,
        "incident": (updated or incident).model_dump(mode="json"),
    }


@router.post("/incidents/{incident_id}/transcripts")
async def append_incident_transcript(
    incident_id: str,
    body: TranscriptCreateRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    entry = await c.repo.add_transcript(incident.id, body)
    entry_dict = entry.model_dump(mode="json")
    await c.ws_hub.broadcast_hospital(
        incident.hospital_id,
        "transcript.delta",
        {
            **entry_dict,
            "call_sid": incident.exotel_call_sid,
        },
    )
    return {"transcript": entry_dict}


@router.post("/incidents/{incident_id}/allocate")
async def trigger_allocation(
    incident_id: str,
    wait: bool = Query(default=False),
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    incident = await c.repo.get_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")
    if incident.lat is None or incident.lng is None:
        raise HTTPException(status_code=400, detail="Incident does not have coordinates locked yet")

    if wait:
        res = await c.allocator.allocate_for_incident(incident.id)
        return {
            "status": res.status,
            "incident": res.incident.model_dump(mode="json"),
            "ambulance": res.ambulance.model_dump(mode="json") if res.ambulance else None,
            "offer": res.offer.model_dump(mode="json") if res.offer else None,
        }

    c.allocator.start_allocation_background(incident.id)
    return {"status": "ALLOCATION_STARTED", "incident_id": incident.id}


@router.post("/incidents/{incident_id}/prep-status")
async def update_prep_status(
    incident_id: str,
    body: PrepStatusRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    updates: dict[str, bool] = {}
    if body.checklist:
        updates.update({str(k): bool(v) for k, v in body.checklist.items()})
    for key in ("bed_assigned", "trauma_team_notified", "equipment_ready"):
        val = getattr(body, key)
        if val is not None:
            updates[key] = bool(val)

    updated = await c.repo.update_prep_checklist(incident_id, updates)
    if updated is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {incident_id}")

    await c.ws_hub.broadcast_hospital(
        updated.hospital_id,
        "incident.prep_updated",
        {
            "incident_id": updated.id,
            "call_sid": updated.exotel_call_sid,
            "prep_checklist": updated.prep_checklist,
            "updated_by": body.updated_by,
        },
    )
    return {"incident": updated.model_dump(mode="json")}


@router.post("/incidents/{incident_id}/reassign")
async def reassign_ambulance(
    incident_id: str,
    body: ReassignRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        updated_inc, updated_amb = await c.allocator.manual_reassign(
            incident_id=incident_id,
            ambulance_id=body.ambulance_id,
            reason=body.reason,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return {
        "status": "REASSIGNED",
        "incident": updated_inc.model_dump(mode="json"),
        "ambulance": updated_amb.model_dump(mode="json"),
    }
