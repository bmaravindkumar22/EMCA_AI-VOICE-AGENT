"""Test doubles for Postgres, Redis and the routing service. Never imported by the app."""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import timedelta
from typing import Any

from app.models.schemas import (
    Ambulance, AmbulanceStatus, AmbulanceType, DispatchOffer, Hospital, Incident,
    IncidentCreateRequest, IncidentStatus, IncidentTriagePatch, LocationStatus, OfferStatus,
    TranscriptCreateRequest, TranscriptEntry, TriageSeverity, utc_now,
)
from app.services.eta import ETACalculator, ETAResult, haversine_meters


class FakeETA(ETACalculator):
    async def estimate_eta(self, orig_lat, orig_lng, dest_lat, dest_lng) -> ETAResult:
        meters = haversine_meters(orig_lat, orig_lng, dest_lat, dest_lng)
        return ETAResult(distance_meters=meters, eta_seconds=max(60, int(meters / 9)), provider="test")


class InMemoryDispatchRepository:
    async def get_user(self, username):
        return self.users.get(username)

    async def save_user(self, username, password_hash, role, ambulance_id):
        self.users[username] = {"username": username, "password_hash": password_hash, "role": role, "ambulance_id": ambulance_id}

    async def delete_user(self, username):
        self.users.pop(username, None)

    async def set_push_token(self, username, push_token):
        self.users[username]["push_token"] = push_token

    async def push_token_for_ambulance(self, ambulance_id):
        return next((u.get("push_token") for u in self.users.values() if u["ambulance_id"] == ambulance_id), None)

    """In-memory repository mirroring the PostgreSQL + PostGIS schema for tests & local execution."""

    DEFAULT_HOSPITAL_ID = "11111111-1111-1111-1111-111111111101"

    def __init__(self, seed_demo: bool = True) -> None:
        self.users: dict = {}
        self.hospitals: dict[str, Hospital] = {}
        self.ambulances: dict[str, Ambulance] = {}
        self.incidents: dict[str, Incident] = {}
        self.call_sid_to_id: dict[str, str] = {}
        self.token_to_id: dict[str, str] = {}
        self.transcripts: dict[str, list[TranscriptEntry]] = {}
        self.offers: dict[str, DispatchOffer] = {}
        self._transcript_seq = 0
        if seed_demo:
            self._seed_demo_data()

    def _seed_demo_data(self) -> None:
        now = utc_now()
        self.hospitals[self.DEFAULT_HOSPITAL_ID] = Hospital(
            id=self.DEFAULT_HOSPITAL_ID,
            name="Chennai Central Trauma & Emergency Hospital",
            phone_number="+914422220108",
            lat=13.0827,
            lng=80.2707,
            er_beds_available=8,
            icu_beds_available=4,
            created_at=now,
        )
        demo_units = [
            ("22222222-2222-2222-2222-222222222101", "TN-01-EM-1081", AmbulanceType.ALS, "Karthik R", "+919840011001", 13.0827, 80.2707),
            ("22222222-2222-2222-2222-222222222102", "TN-01-EM-1082", AmbulanceType.BLS, "Murugan S", "+919840011002", 13.0604, 80.2496),
            ("22222222-2222-2222-2222-222222222103", "TN-01-EM-1083", AmbulanceType.ICU, "Senthil K", "+919840011003", 13.0950, 80.2120),
            ("22222222-2222-2222-2222-222222222104", "TN-01-EM-1084", AmbulanceType.ALS, "Prakash V", "+919840011004", 13.0108, 80.2206),
        ]
        for aid, veh, atype, driver, phone, lat, lng in demo_units:
            self.ambulances[aid] = Ambulance(
                id=aid,
                hospital_id=self.DEFAULT_HOSPITAL_ID,
                vehicle_number=veh,
                ambulance_type=atype,
                driver_name=driver,
                driver_phone=phone,
                status=AmbulanceStatus.AVAILABLE,
                lat=lat,
                lng=lng,
                last_heartbeat_at=now,
                updated_at=now,
            )

    async def list_hospitals(self) -> list[Hospital]:
        return list(self.hospitals.values())

    async def get_hospital(self, hospital_id: str) -> Hospital | None:
        return self.hospitals.get(hospital_id)

    async def list_ambulances(self) -> list[Ambulance]:
        return list(self.ambulances.values())

    async def get_ambulance(self, ambulance_id: str) -> Ambulance | None:
        return self.ambulances.get(ambulance_id)

    async def update_ambulance_status(
        self,
        ambulance_id: str,
        status: AmbulanceStatus,
        lat: float | None = None,
        lng: float | None = None,
    ) -> Ambulance | None:
        amb = self.ambulances.get(ambulance_id)
        if amb is None:
            return None
        amb.status = status
        now = utc_now()
        if lat is not None and lng is not None:
            amb.lat = lat
            amb.lng = lng
        amb.last_heartbeat_at = now
        amb.updated_at = now
        return amb

    async def update_ambulance_location(
        self,
        ambulance_id: str,
        lat: float,
        lng: float,
        heading: float = 0.0,
        speed_kmh: float = 0.0,
    ) -> Ambulance | None:
        amb = self.ambulances.get(ambulance_id)
        if amb is None:
            return None
        now = utc_now()
        amb.lat = lat
        amb.lng = lng
        amb.heading = heading
        amb.speed_kmh = speed_kmh
        amb.last_heartbeat_at = now
        amb.updated_at = now
        return amb

    async def find_candidate_ambulances(
        self,
        lat: float,
        lng: float,
        radius_meters: float,
        max_heartbeat_age_s: float,
        limit: int = 5,
    ) -> list[tuple[Ambulance, float]]:
        cutoff = utc_now() - timedelta(seconds=max_heartbeat_age_s)
        results: list[tuple[Ambulance, float]] = []
        for amb in self.ambulances.values():
            if amb.status != AmbulanceStatus.AVAILABLE:
                continue
            if amb.lat is None or amb.lng is None:
                continue
            if amb.last_heartbeat_at is not None and amb.last_heartbeat_at < cutoff:
                continue
            dist_m = haversine_meters(lat, lng, amb.lat, amb.lng)
            if dist_m <= radius_meters:
                results.append((amb, dist_m))
        results.sort(key=lambda item: item[1])
        return results[:limit]

    async def create_incident(self, req: IncidentCreateRequest) -> Incident:
        existing_id = self.call_sid_to_id.get(req.exotel_call_sid)
        if existing_id and existing_id in self.incidents:
            return self.incidents[existing_id]

        iid = req.id or str(uuid.uuid4())
        now = utc_now()
        inc = Incident(
            id=iid,
            exotel_call_sid=req.exotel_call_sid,
            hospital_id=req.hospital_id or (self.DEFAULT_HOSPITAL_ID if self.hospitals else None),
            caller_phone=req.caller_phone,
            detected_language=req.detected_language,
            emotion_state=req.emotion_state,
            emotion_score=req.emotion_score,
            location_token=req.location_token,
            created_at=now,
            updated_at=now,
        )
        self.incidents[iid] = inc
        self.call_sid_to_id[req.exotel_call_sid] = iid
        if req.location_token:
            self.token_to_id[req.location_token] = iid
        self.transcripts.setdefault(iid, [])
        return inc

    async def get_incident(self, incident_id_or_call_sid: str) -> Incident | None:
        if incident_id_or_call_sid in self.incidents:
            return self.incidents[incident_id_or_call_sid]
        mapped = self.call_sid_to_id.get(incident_id_or_call_sid)
        return self.incidents.get(mapped) if mapped else None

    async def get_incident_by_token(self, token: str) -> Incident | None:
        mapped = self.token_to_id.get(token)
        return self.incidents.get(mapped) if mapped else None

    async def list_incidents(self, status: str | None = None) -> list[Incident]:
        items = list(self.incidents.values())
        if status:
            items = [i for i in items if i.status.value == status]
        sev_rank = {
            TriageSeverity.CRITICAL: 0,
            TriageSeverity.URGENT: 1,
            TriageSeverity.MODERATE: 2,
            TriageSeverity.UNKNOWN: 3,
        }
        items.sort(key=lambda i: (sev_rank.get(i.triage_severity, 9), -i.created_at.timestamp()))
        return items

    async def set_incident_token(self, incident_id: str, token: str) -> Incident | None:
        inc = await self.get_incident(incident_id)
        if inc is None:
            return None
        inc.location_token = token
        if inc.status == IncidentStatus.CALL_ACTIVE:
            inc.status = IncidentStatus.LOCATING
        inc.updated_at = utc_now()
        self.token_to_id[token] = inc.id
        return inc

    async def update_incident_triage(self, incident_id: str, patch: IncidentTriagePatch) -> Incident | None:
        inc = await self.get_incident(incident_id)
        if inc is None:
            return None
        for field_name in (
            "detected_language",
            "emotion_state",
            "emotion_score",
            "triage_severity",
            "patient_count",
            "consciousness_status",
            "breathing_status",
            "bleeding_status",
            "injury_summary",
            "suspected_injuries",
            "hospital_prep_requirements",
            "status",
        ):
            val = getattr(patch, field_name)
            if val is not None:
                setattr(inc, field_name, val)
        inc.updated_at = utc_now()
        return inc

    async def set_incident_location(
        self,
        incident_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        location_status: LocationStatus,
    ) -> Incident | None:
        inc = await self.get_incident(incident_id)
        if inc is None:
            return None
        inc.lat = lat
        inc.lng = lng
        inc.location_accuracy_m = accuracy_m
        inc.address_text = address_text
        inc.location_status = location_status
        if inc.status in {IncidentStatus.CALL_ACTIVE, IncidentStatus.LOCATING}:
            inc.status = IncidentStatus.DISPATCHING
        inc.updated_at = utc_now()
        return inc

    async def set_incident_dispatch(
        self,
        incident_id: str,
        status: IncidentStatus,
        assigned_ambulance_id: str | None = None,
        estimated_eta_seconds: int | None = None,
    ) -> Incident | None:
        inc = await self.get_incident(incident_id)
        if inc is None:
            return None
        inc.status = status
        if assigned_ambulance_id is not None:
            inc.assigned_ambulance_id = assigned_ambulance_id
        if estimated_eta_seconds is not None:
            inc.estimated_eta_seconds = estimated_eta_seconds
        inc.updated_at = utc_now()
        return inc

    async def update_prep_checklist(self, incident_id: str, updates: dict[str, bool]) -> Incident | None:
        inc = await self.get_incident(incident_id)
        if inc is None:
            return None
        inc.prep_checklist.update(updates)
        inc.updated_at = utc_now()
        return inc

    async def add_transcript(self, incident_id: str, req: TranscriptCreateRequest) -> TranscriptEntry:
        inc = await self.get_incident(incident_id)
        target_id = inc.id if inc else incident_id
        self._transcript_seq += 1
        entry = TranscriptEntry(
            id=self._transcript_seq,
            incident_id=target_id,
            speaker=req.speaker,
            language=req.language,
            text_original=req.text_original,
            text_english=req.text_english or req.text_original,
            emotion_label=req.emotion_label,
            confidence=req.confidence,
            created_at=utc_now(),
        )
        self.transcripts.setdefault(target_id, []).append(entry)
        return entry

    async def list_transcripts(self, incident_id: str) -> list[TranscriptEntry]:
        inc = await self.get_incident(incident_id)
        target_id = inc.id if inc else incident_id
        return list(self.transcripts.get(target_id, []))

    async def create_dispatch_offer(
        self,
        incident_id: str,
        ambulance_id: str,
        distance_meters: float,
        eta_seconds: int,
    ) -> DispatchOffer:
        offer = DispatchOffer(
            id=str(uuid.uuid4()),
            incident_id=incident_id,
            ambulance_id=ambulance_id,
            offer_status=OfferStatus.PENDING,
            distance_meters=round(distance_meters, 1),
            eta_seconds=eta_seconds,
            offered_at=utc_now(),
        )
        self.offers[offer.id] = offer
        return offer

    async def get_offer(self, offer_id: str) -> DispatchOffer | None:
        return self.offers.get(offer_id)

    async def update_offer_status(self, offer_id: str, status: OfferStatus) -> DispatchOffer | None:
        offer = self.offers.get(offer_id)
        if offer is None:
            return None
        offer.offer_status = status
        offer.responded_at = utc_now()
        return offer

    async def list_offers_for_incident(self, incident_id: str) -> list[DispatchOffer]:
        items = [o for o in self.offers.values() if o.incident_id == incident_id]
        items.sort(key=lambda o: o.offered_at)
        return items

    async def aclose(self) -> None:
        return None


class InMemoryLockAndTokenStore:
    """Thread/task-safe in-memory lock & TTL token store for local dev and tests."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._ambulance_locks: dict[str, tuple[str, float]] = {}
        self._geo_tokens: dict[str, tuple[dict[str, Any], float]] = {}

    async def acquire_ambulance_lock(self, ambulance_id: str, ttl_seconds: int = 20) -> str | None:
        async with self._lock:
            now = time.monotonic()
            existing = self._ambulance_locks.get(ambulance_id)
            if existing is not None and existing[1] > now:
                return None
            owner_token = uuid.uuid4().hex
            self._ambulance_locks[ambulance_id] = (owner_token, now + ttl_seconds)
            return owner_token

    async def release_ambulance_lock(self, ambulance_id: str, owner_token: str) -> None:
        async with self._lock:
            existing = self._ambulance_locks.get(ambulance_id)
            if existing is not None and existing[0] == owner_token:
                self._ambulance_locks.pop(ambulance_id, None)

    async def set_geo_token(self, token: str, payload: dict[str, Any], ttl_seconds: int = 1800) -> None:
        async with self._lock:
            self._geo_tokens[token] = (dict(payload), time.monotonic() + ttl_seconds)

    async def get_geo_token(self, token: str) -> dict[str, Any] | None:
        async with self._lock:
            entry = self._geo_tokens.get(token)
            if entry is None:
                return None
            payload, expires_at = entry
            if time.monotonic() > expires_at:
                self._geo_tokens.pop(token, None)
                return None
            return dict(payload)

    async def delete_geo_token(self, token: str) -> None:
        async with self._lock:
            self._geo_tokens.pop(token, None)

    async def aclose(self) -> None:
        return None
