"""Ambulance Driver REST endpoints: duty status, GPS heartbeat, offer ACCEPT/REJECT, and trip lifecycle."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.dependencies import DispatchContainer, get_container
from app.models.schemas import (
    AmbulanceStatus,
    DriverLocationRequest,
    DriverStatusRequest,
    IncidentStatus,
    OfferResponseRequest,
    TripStatusRequest,
)

async def own_ambulance_only(request: Request) -> None:
    principal = request.state.principal
    if principal["role"] != "driver":
        return
    body = await request.json()
    if body.get("ambulance_id") != principal["ambulance_id"]:
        raise HTTPException(status_code=403, detail="That is not your ambulance")


router = APIRouter(prefix="/api/v1/driver", tags=["driver"], dependencies=[Depends(own_ambulance_only)])

_TRIP_STATUS_MAP: dict[str, tuple[AmbulanceStatus, IncidentStatus]] = {
    "EN_ROUTE_SCENE": (AmbulanceStatus.EN_ROUTE_SCENE, IncidentStatus.AMBULANCE_EN_ROUTE),
    "ARRIVED_AT_SCENE": (AmbulanceStatus.AT_SCENE, IncidentStatus.ON_SCENE),
    "AT_SCENE": (AmbulanceStatus.AT_SCENE, IncidentStatus.ON_SCENE),
    "PATIENT_ONBOARD": (AmbulanceStatus.TRANSPORTING, IncidentStatus.EN_ROUTE_HOSPITAL),
    "EN_ROUTE_HOSPITAL": (AmbulanceStatus.TRANSPORTING, IncidentStatus.EN_ROUTE_HOSPITAL),
    "TRANSPORTING": (AmbulanceStatus.TRANSPORTING, IncidentStatus.EN_ROUTE_HOSPITAL),
    "HANDED_OVER": (AmbulanceStatus.AVAILABLE, IncidentStatus.HANDED_OVER),
}


@router.post("/status")
async def update_driver_status(
    body: DriverStatusRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    amb = await c.repo.update_ambulance_status(
        ambulance_id=body.ambulance_id,
        status=body.status,
        lat=body.lat,
        lng=body.lng,
    )
    if amb is None:
        raise HTTPException(status_code=404, detail=f"Unknown ambulance: {body.ambulance_id}")

    payload = amb.model_dump(mode="json")
    await c.ws_hub.broadcast_hospital(amb.hospital_id, "ambulance.status_updated", payload)
    return {"ambulance": payload}


@router.post("/location")
async def update_driver_location(
    body: DriverLocationRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    amb = await c.repo.update_ambulance_location(
        ambulance_id=body.ambulance_id,
        lat=body.lat,
        lng=body.lng,
        heading=body.heading,
        speed_kmh=body.speed_kmh,
    )
    if amb is None:
        raise HTTPException(status_code=404, detail=f"Unknown ambulance: {body.ambulance_id}")

    tick_payload: dict[str, Any] = {
        "ambulance_id": amb.id,
        "vehicle_number": amb.vehicle_number,
        "status": amb.status.value,
        "lat": amb.lat,
        "lng": amb.lng,
        "heading": amb.heading,
        "speed_kmh": amb.speed_kmh,
    }
    await c.ws_hub.broadcast_hospital(amb.hospital_id, "ambulance.location_tick", tick_payload)
    return {"ambulance": amb.model_dump(mode="json")}


@router.post("/dispatch/{offer_id}/respond")
async def respond_to_dispatch_offer(
    offer_id: str,
    body: OfferResponseRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        offer = await c.allocator.respond_to_offer(
            offer_id=offer_id,
            ambulance_id=body.ambulance_id,
            decision=body.decision,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"offer": offer.model_dump(mode="json")}


@router.post("/trip-status")
async def update_trip_status(
    body: TripStatusRequest,
    c: DispatchContainer = Depends(get_container),
) -> dict[str, Any]:
    normalized = body.trip_status.strip().upper()
    if normalized not in _TRIP_STATUS_MAP:
        raise HTTPException(status_code=400, detail=f"Unsupported trip_status: {body.trip_status}")

    amb_status, inc_status = _TRIP_STATUS_MAP[normalized]
    amb = await c.repo.get_ambulance(body.ambulance_id)
    if amb is None:
        raise HTTPException(status_code=404, detail=f"Unknown ambulance: {body.ambulance_id}")

    updated_amb = await c.repo.update_ambulance_status(body.ambulance_id, amb_status)

    # Locate active incident assigned to this ambulance
    incidents = await c.repo.list_incidents()
    active_inc = next(
        (
            inc
            for inc in incidents
            if inc.assigned_ambulance_id == body.ambulance_id
            and inc.status not in {IncidentStatus.HANDED_OVER, IncidentStatus.CANCELLED}
        ),
        None,
    )
    updated_inc = None
    if active_inc is not None:
        updated_inc = await c.repo.set_incident_dispatch(active_inc.id, status=inc_status)
        if inc_status == IncidentStatus.HANDED_OVER and active_inc.location_token:
            await c.geo_tokens.revoke_token(active_inc.location_token)

    payload = {
        "ambulance_id": body.ambulance_id,
        "ambulance_status": amb_status.value,
        "trip_status": normalized,
        "incident_id": active_inc.id if active_inc else None,
        "incident_status": inc_status.value if active_inc else None,
        "notes": body.notes,
        "extras": body.extras,
    }
    hospital_id = (updated_inc.hospital_id if updated_inc else None) or amb.hospital_id
    await c.ws_hub.broadcast_hospital(hospital_id, "trip.status_updated", payload)

    return {
        "ambulance": (updated_amb or amb).model_dump(mode="json"),
        "incident": updated_inc.model_dump(mode="json") if updated_inc else None,
    }
