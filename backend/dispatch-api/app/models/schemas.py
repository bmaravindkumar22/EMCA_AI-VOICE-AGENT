"""Pydantic schemas and domain dataclasses matching Section 10 & Section 13 contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AmbulanceType(str, Enum):
    BLS = "BLS"
    ALS = "ALS"
    ICU = "ICU"


class AmbulanceStatus(str, Enum):
    OFFLINE = "OFFLINE"
    AVAILABLE = "AVAILABLE"
    OFFERED = "OFFERED"
    DISPATCHED = "DISPATCHED"
    EN_ROUTE_SCENE = "EN_ROUTE_SCENE"
    AT_SCENE = "AT_SCENE"
    TRANSPORTING = "TRANSPORTING"
    AT_HOSPITAL = "AT_HOSPITAL"


class LocationStatus(str, Enum):
    PENDING = "PENDING"
    RECEIVED = "RECEIVED"
    MANUAL = "MANUAL"
    FAILED = "FAILED"


class TriageSeverity(str, Enum):
    CRITICAL = "CRITICAL"
    URGENT = "URGENT"
    MODERATE = "MODERATE"
    UNKNOWN = "UNKNOWN"


class IncidentStatus(str, Enum):
    CALL_ACTIVE = "CALL_ACTIVE"
    LOCATING = "LOCATING"
    DISPATCHING = "DISPATCHING"
    AMBULANCE_EN_ROUTE = "AMBULANCE_EN_ROUTE"
    ON_SCENE = "ON_SCENE"
    EN_ROUTE_HOSPITAL = "EN_ROUTE_HOSPITAL"
    HANDED_OVER = "HANDED_OVER"
    CANCELLED = "CANCELLED"


class OfferStatus(str, Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    TIMED_OUT = "TIMED_OUT"


class Hospital(BaseModel):
    id: str
    name: str
    phone_number: str
    lat: float
    lng: float
    er_beds_available: int = 0
    icu_beds_available: int = 0
    created_at: datetime = Field(default_factory=utc_now)


class Ambulance(BaseModel):
    id: str
    hospital_id: str | None = None
    vehicle_number: str
    ambulance_type: AmbulanceType
    driver_name: str
    driver_phone: str
    fcm_token: str | None = None
    status: AmbulanceStatus = AmbulanceStatus.OFFLINE
    lat: float | None = None
    lng: float | None = None
    heading: float = 0.0
    speed_kmh: float = 0.0
    last_heartbeat_at: datetime | None = None
    updated_at: datetime = Field(default_factory=utc_now)


class TranscriptEntry(BaseModel):
    id: int | None = None
    incident_id: str
    speaker: str  # CALLER | AGENT | SYSTEM
    language: str = "ta-IN"
    text_original: str
    text_english: str = ""
    emotion_label: str = "CALM_FOCUSED"
    confidence: float = 1.0
    created_at: datetime = Field(default_factory=utc_now)


class DispatchOffer(BaseModel):
    id: str
    incident_id: str
    ambulance_id: str
    offer_status: OfferStatus = OfferStatus.PENDING
    distance_meters: float = 0.0
    eta_seconds: int = 0
    offered_at: datetime = Field(default_factory=utc_now)
    responded_at: datetime | None = None


class Incident(BaseModel):
    id: str
    exotel_call_sid: str
    hospital_id: str | None = None
    caller_phone: str
    detected_language: str = "ta-IN"
    emotion_state: str = "CALM_FOCUSED"
    emotion_score: float = 0.0

    location_token: str | None = None
    location_status: LocationStatus = LocationStatus.PENDING
    lat: float | None = None
    lng: float | None = None
    location_accuracy_m: float | None = None
    address_text: str | None = None

    triage_severity: TriageSeverity = TriageSeverity.UNKNOWN
    patient_count: int = 1
    consciousness_status: str | None = None
    breathing_status: str | None = None
    bleeding_status: str | None = None
    injury_summary: str | None = None
    suspected_injuries: list[str] = Field(default_factory=list)
    hospital_prep_requirements: list[str] = Field(default_factory=list)
    prep_checklist: dict[str, bool] = Field(
        default_factory=lambda: {
            "bed_assigned": False,
            "trauma_team_notified": False,
            "equipment_ready": False,
        }
    )

    assigned_ambulance_id: str | None = None
    status: IncidentStatus = IncidentStatus.CALL_ACTIVE
    estimated_eta_seconds: int | None = None
    call_recording_s3_url: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class IncidentCreateRequest(BaseModel):
    id: str | None = None
    exotel_call_sid: str
    hospital_id: str | None = None
    caller_phone: str = "+919840099108"
    detected_language: str = "ta-IN"
    emotion_state: str = "CALM_FOCUSED"
    emotion_score: float = 0.0
    location_token: str | None = None


class IncidentTriagePatch(BaseModel):
    detected_language: str | None = None
    emotion_state: str | None = None
    emotion_score: float | None = None
    triage_severity: TriageSeverity | None = None
    patient_count: int | None = None
    consciousness_status: str | None = None
    breathing_status: str | None = None
    bleeding_status: str | None = None
    injury_summary: str | None = None
    suspected_injuries: list[str] | None = None
    hospital_prep_requirements: list[str] | None = None
    status: IncidentStatus | None = None


class TranscriptCreateRequest(BaseModel):
    speaker: str
    language: str = "ta-IN"
    text_original: str
    text_english: str = ""
    emotion_label: str = "CALM_FOCUSED"
    confidence: float = 1.0


class LocationSubmitRequest(BaseModel):
    lat: float
    lng: float
    accuracy: float | None = None
    accuracy_m: float | None = None
    source: str = "gps"
    landmark_note: str = ""
    address_text: str = ""
    wait_for_dispatch: bool = False


class PrepStatusRequest(BaseModel):
    bed_assigned: bool | None = None
    trauma_team_notified: bool | None = None
    equipment_ready: bool | None = None
    checklist: dict[str, bool] | None = None
    updated_by: str = "er_desk"


class ReassignRequest(BaseModel):
    ambulance_id: str
    reason: str = "manual_override"


class DriverStatusRequest(BaseModel):
    ambulance_id: str
    status: AmbulanceStatus
    lat: float | None = None
    lng: float | None = None


class DriverLocationRequest(BaseModel):
    ambulance_id: str
    lat: float
    lng: float
    heading: float = 0.0
    speed_kmh: float = 0.0


class OfferResponseRequest(BaseModel):
    ambulance_id: str
    decision: str  # ACCEPT | REJECT


class TripStatusRequest(BaseModel):
    ambulance_id: str
    trip_status: str  # EN_ROUTE_SCENE | ARRIVED_AT_SCENE | PATIENT_ONBOARD | EN_ROUTE_HOSPITAL | HANDED_OVER
    notes: str = ""
    extras: dict[str, Any] = Field(default_factory=dict)
