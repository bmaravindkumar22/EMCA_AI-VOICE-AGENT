"""Where the assigned ambulance is, for the hospital screen and the caller's link."""

from __future__ import annotations

import logging
import time
from typing import Any

from app.dependencies import DispatchContainer
from app.models.schemas import Incident, IncidentStatus
from app.services.eta import ETAError

logger = logging.getLogger(__name__)

# Screens poll every few seconds; the routing service is asked far less often.
_ETA_TTL_S = 15.0
_eta_cache: dict[tuple[str, str], tuple[float, int, float]] = {}

_STAGES = {
    IncidentStatus.AMBULANCE_EN_ROUTE: "on_the_way",
    IncidentStatus.ON_SCENE: "arrived",
    IncidentStatus.EN_ROUTE_HOSPITAL: "to_hospital",
    IncidentStatus.HANDED_OVER: "done",
    IncidentStatus.CANCELLED: "cancelled",
}


async def tracking_view(c: DispatchContainer, incident: Incident) -> dict[str, Any]:
    """The trip as it stands now. The ambulance is only shown while it is on this trip."""
    stage = _STAGES.get(incident.status) or ("finding" if incident.lat is not None else "waiting_location")
    view: dict[str, Any] = {
        "stage": stage,
        "scene": None if incident.lat is None else {"lat": incident.lat, "lng": incident.lng},
        "destination": None,
        "ambulance": None,
        "eta_seconds": None,
        "distance_meters": None,
    }
    if stage not in {"on_the_way", "arrived", "to_hospital"} or not incident.assigned_ambulance_id:
        return view
    amb = await c.repo.get_ambulance(incident.assigned_ambulance_id)
    if amb is None:
        return view
    view["ambulance"] = {
        "vehicle_number": amb.vehicle_number,
        "ambulance_type": amb.ambulance_type.value,
        "driver_name": amb.driver_name,
        "driver_phone": amb.driver_phone,
        "lat": amb.lat,
        "lng": amb.lng,
        "heading": amb.heading,
        "last_seen": amb.last_heartbeat_at.isoformat() if amb.last_heartbeat_at else None,
    }

    if stage == "on_the_way":
        view["destination"] = view["scene"]
    elif stage == "to_hospital" and incident.hospital_id:
        hospital = await c.repo.get_hospital(incident.hospital_id)
        if hospital:
            view["destination"] = {"lat": hospital.lat, "lng": hospital.lng, "name": hospital.name}

    target = view["destination"]
    if target and amb.lat is not None and amb.lng is not None:
        key = (incident.id, stage)
        cached = _eta_cache.get(key)
        if cached is None or time.monotonic() - cached[0] > _ETA_TTL_S:
            try:
                eta = await c.eta.estimate_eta(amb.lat, amb.lng, target["lat"], target["lng"])
                cached = (time.monotonic(), eta.eta_seconds, eta.distance_meters)
                _eta_cache[key] = cached
            except ETAError as exc:
                logger.error("No live ETA for incident %s: %s", incident.id, exc)
                cached = None  # show no time rather than a stale or guessed one
        if cached:
            view["eta_seconds"], view["distance_meters"] = cached[1], cached[2]
    return view
