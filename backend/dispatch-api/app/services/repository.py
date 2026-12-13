"""Dispatch & Medical data repository (PostgreSQL + PostGIS via asyncpg, with in-memory fallback)."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Protocol

from app.models.schemas import (
    Ambulance,
    AmbulanceStatus,
    AmbulanceType,
    DispatchOffer,
    Hospital,
    Incident,
    IncidentCreateRequest,
    IncidentStatus,
    IncidentTriagePatch,
    LocationStatus,
    OfferStatus,
    TranscriptCreateRequest,
    TranscriptEntry,
    TriageSeverity,
    utc_now,
)
from app.services.eta import haversine_meters

logger = logging.getLogger(__name__)


class DispatchRepository(Protocol):
    async def list_hospitals(self) -> list[Hospital]: ...

    async def get_hospital(self, hospital_id: str) -> Hospital | None: ...

    async def list_ambulances(self) -> list[Ambulance]: ...

    async def get_ambulance(self, ambulance_id: str) -> Ambulance | None: ...

    async def update_ambulance_status(
        self,
        ambulance_id: str,
        status: AmbulanceStatus,
        lat: float | None = None,
        lng: float | None = None,
    ) -> Ambulance | None: ...

    async def update_ambulance_location(
        self,
        ambulance_id: str,
        lat: float,
        lng: float,
        heading: float = 0.0,
        speed_kmh: float = 0.0,
    ) -> Ambulance | None: ...

    async def find_candidate_ambulances(
        self,
        lat: float,
        lng: float,
        radius_meters: float,
        max_heartbeat_age_s: float,
        limit: int = 5,
    ) -> list[tuple[Ambulance, float]]: ...

    async def create_incident(self, req: IncidentCreateRequest) -> Incident: ...

    async def get_incident(self, incident_id_or_call_sid: str) -> Incident | None: ...

    async def get_incident_by_token(self, token: str) -> Incident | None: ...

    async def list_incidents(self, status: str | None = None) -> list[Incident]: ...

    async def set_incident_token(self, incident_id: str, token: str) -> Incident | None: ...

    async def update_incident_triage(self, incident_id: str, patch: IncidentTriagePatch) -> Incident | None: ...

    async def set_incident_location(
        self,
        incident_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        location_status: LocationStatus,
    ) -> Incident | None: ...

    async def set_incident_dispatch(
        self,
        incident_id: str,
        status: IncidentStatus,
        assigned_ambulance_id: str | None = None,
        estimated_eta_seconds: int | None = None,
    ) -> Incident | None: ...

    async def update_prep_checklist(self, incident_id: str, updates: dict[str, bool]) -> Incident | None: ...

    async def add_transcript(self, incident_id: str, req: TranscriptCreateRequest) -> TranscriptEntry: ...

    async def list_transcripts(self, incident_id: str) -> list[TranscriptEntry]: ...

    async def create_dispatch_offer(
        self,
        incident_id: str,
        ambulance_id: str,
        distance_meters: float,
        eta_seconds: int,
    ) -> DispatchOffer: ...

    async def get_offer(self, offer_id: str) -> DispatchOffer | None: ...

    async def update_offer_status(self, offer_id: str, status: OfferStatus) -> DispatchOffer | None: ...

    async def list_offers_for_incident(self, incident_id: str) -> list[DispatchOffer]: ...

    async def aclose(self) -> None: ...


class InMemoryDispatchRepository:
    """In-memory repository mirroring the PostgreSQL + PostGIS schema for tests & local execution."""

    DEFAULT_HOSPITAL_ID = "11111111-1111-1111-1111-111111111101"

    def __init__(self, seed_demo: bool = True) -> None:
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


class PostgresDispatchRepository:
    """PostgreSQL + PostGIS repository backed by asyncpg connection pool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    @staticmethod
    def _row_to_hospital(row: Any) -> Hospital:
        return Hospital(
            id=str(row["id"]),
            name=row["name"],
            phone_number=row["phone_number"],
            lat=float(row["lat"]),
            lng=float(row["lng"]),
            er_beds_available=int(row["er_beds_available"]),
            icu_beds_available=int(row["icu_beds_available"]),
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_ambulance(row: Any) -> Ambulance:
        return Ambulance(
            id=str(row["id"]),
            hospital_id=str(row["hospital_id"]) if row["hospital_id"] else None,
            vehicle_number=row["vehicle_number"],
            ambulance_type=AmbulanceType(row["ambulance_type"]),
            driver_name=row["driver_name"],
            driver_phone=row["driver_phone"],
            fcm_token=row["fcm_token"],
            status=AmbulanceStatus(row["status"]),
            lat=float(row["lat"]) if row["lat"] is not None else None,
            lng=float(row["lng"]) if row["lng"] is not None else None,
            heading=float(row["heading"] or 0.0),
            speed_kmh=float(row["speed_kmh"] or 0.0),
            last_heartbeat_at=row["last_heartbeat_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _decode_json_field(val: Any, default: Any) -> Any:
        if val is None:
            return default
        if isinstance(val, str):
            return json.loads(val)
        return val

    @classmethod
    def _row_to_incident(cls, row: Any) -> Incident:
        return Incident(
            id=str(row["id"]),
            exotel_call_sid=row["exotel_call_sid"],
            hospital_id=str(row["hospital_id"]) if row["hospital_id"] else None,
            caller_phone=row["caller_phone"],
            detected_language=row["detected_language"],
            emotion_state=row["emotion_state"],
            emotion_score=float(row["emotion_score"] or 0.0),
            location_token=row["location_token"],
            location_status=LocationStatus(row["location_status"]),
            lat=float(row["lat"]) if row["lat"] is not None else None,
            lng=float(row["lng"]) if row["lng"] is not None else None,
            location_accuracy_m=float(row["location_accuracy_m"]) if row["location_accuracy_m"] is not None else None,
            address_text=row["address_text"],
            triage_severity=TriageSeverity(row["triage_severity"]),
            patient_count=int(row["patient_count"] or 1),
            consciousness_status=row["consciousness_status"],
            breathing_status=row["breathing_status"],
            bleeding_status=row["bleeding_status"],
            injury_summary=row["injury_summary"],
            suspected_injuries=cls._decode_json_field(row["suspected_injuries"], []),
            hospital_prep_requirements=cls._decode_json_field(row["hospital_prep_requirements"], []),
            prep_checklist=cls._decode_json_field(
                row["prep_checklist"],
                {"bed_assigned": False, "trauma_team_notified": False, "equipment_ready": False},
            ),
            assigned_ambulance_id=str(row["assigned_ambulance_id"]) if row["assigned_ambulance_id"] else None,
            status=IncidentStatus(row["status"]),
            estimated_eta_seconds=int(row["estimated_eta_seconds"]) if row["estimated_eta_seconds"] is not None else None,
            call_recording_s3_url=row["call_recording_s3_url"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _row_to_offer(row: Any) -> DispatchOffer:
        return DispatchOffer(
            id=str(row["id"]),
            incident_id=str(row["incident_id"]),
            ambulance_id=str(row["ambulance_id"]),
            offer_status=OfferStatus(row["offer_status"]),
            distance_meters=float(row["distance_meters"] or 0.0),
            eta_seconds=int(row["eta_seconds"] or 0),
            offered_at=row["offered_at"],
            responded_at=row["responded_at"],
        )

    async def list_hospitals(self) -> list[Hospital]:
        rows = await self._pool.fetch(
            """
            SELECT id, name, phone_number,
                   ST_Y(location::geometry) AS lat, ST_X(location::geometry) AS lng,
                   er_beds_available, icu_beds_available, created_at
            FROM hospitals
            ORDER BY created_at ASC
            """
        )
        return [self._row_to_hospital(r) for r in rows]

    async def get_hospital(self, hospital_id: str) -> Hospital | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, name, phone_number,
                   ST_Y(location::geometry) AS lat, ST_X(location::geometry) AS lng,
                   er_beds_available, icu_beds_available, created_at
            FROM hospitals WHERE id = $1::uuid
            """,
            hospital_id,
        )
        return self._row_to_hospital(row) if row else None

    async def list_ambulances(self) -> list[Ambulance]:
        rows = await self._pool.fetch(
            """
            SELECT id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
                   fcm_token, status,
                   ST_Y(current_location::geometry) AS lat, ST_X(current_location::geometry) AS lng,
                   heading, speed_kmh, last_heartbeat_at, updated_at
            FROM ambulances
            ORDER BY vehicle_number ASC
            """
        )
        return [self._row_to_ambulance(r) for r in rows]

    async def get_ambulance(self, ambulance_id: str) -> Ambulance | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
                   fcm_token, status,
                   ST_Y(current_location::geometry) AS lat, ST_X(current_location::geometry) AS lng,
                   heading, speed_kmh, last_heartbeat_at, updated_at
            FROM ambulances WHERE id = $1::uuid
            """,
            ambulance_id,
        )
        return self._row_to_ambulance(row) if row else None

    async def update_ambulance_status(
        self,
        ambulance_id: str,
        status: AmbulanceStatus,
        lat: float | None = None,
        lng: float | None = None,
    ) -> Ambulance | None:
        row = await self._pool.fetchrow(
            """
            UPDATE ambulances
            SET status = $2,
                current_location = CASE
                    WHEN $3::double precision IS NOT NULL AND $4::double precision IS NOT NULL
                    THEN ST_SetSRID(ST_MakePoint($4, $3), 4326)::geography
                    ELSE current_location
                END,
                last_heartbeat_at = NOW(),
                updated_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
                      fcm_token, status,
                      ST_Y(current_location::geometry) AS lat, ST_X(current_location::geometry) AS lng,
                      heading, speed_kmh, last_heartbeat_at, updated_at
            """,
            ambulance_id,
            status.value,
            lat,
            lng,
        )
        return self._row_to_ambulance(row) if row else None

    async def update_ambulance_location(
        self,
        ambulance_id: str,
        lat: float,
        lng: float,
        heading: float = 0.0,
        speed_kmh: float = 0.0,
    ) -> Ambulance | None:
        row = await self._pool.fetchrow(
            """
            UPDATE ambulances
            SET current_location = ST_SetSRID(ST_MakePoint($3, $2), 4326)::geography,
                heading = $4,
                speed_kmh = $5,
                last_heartbeat_at = NOW(),
                updated_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
                      fcm_token, status,
                      ST_Y(current_location::geometry) AS lat, ST_X(current_location::geometry) AS lng,
                      heading, speed_kmh, last_heartbeat_at, updated_at
            """,
            ambulance_id,
            lat,
            lng,
            heading,
            speed_kmh,
        )
        return self._row_to_ambulance(row) if row else None

    async def find_candidate_ambulances(
        self,
        lat: float,
        lng: float,
        radius_meters: float,
        max_heartbeat_age_s: float,
        limit: int = 5,
    ) -> list[tuple[Ambulance, float]]:
        rows = await self._pool.fetch(
            """
            SELECT id, hospital_id, vehicle_number, ambulance_type, driver_name, driver_phone,
                   fcm_token, status,
                   ST_Y(current_location::geometry) AS lat, ST_X(current_location::geometry) AS lng,
                   heading, speed_kmh, last_heartbeat_at, updated_at,
                   ST_Distance(current_location, ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography) AS dist_m
            FROM ambulances
            WHERE status = 'AVAILABLE'
              AND current_location IS NOT NULL
              AND last_heartbeat_at >= NOW() - ($4::double precision * INTERVAL '1 second')
              AND ST_DWithin(current_location, ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography, $3)
            ORDER BY dist_m ASC
            LIMIT $5
            """,
            lat,
            lng,
            radius_meters,
            max_heartbeat_age_s,
            limit,
        )
        return [(self._row_to_ambulance(r), float(r["dist_m"])) for r in rows]

    _INCIDENT_COLS = """
        id, exotel_call_sid, hospital_id, caller_phone, detected_language, emotion_state, emotion_score,
        location_token, location_status,
        ST_Y(accident_location::geometry) AS lat, ST_X(accident_location::geometry) AS lng,
        location_accuracy_m, address_text, triage_severity, patient_count,
        consciousness_status, breathing_status, bleeding_status, injury_summary,
        suspected_injuries, hospital_prep_requirements, prep_checklist,
        assigned_ambulance_id, status, estimated_eta_seconds, call_recording_s3_url, created_at, updated_at
    """

    async def create_incident(self, req: IncidentCreateRequest) -> Incident:
        iid = req.id or str(uuid.uuid4())
        row = await self._pool.fetchrow(
            f"""
            INSERT INTO incidents (
                id, exotel_call_sid, hospital_id, caller_phone, detected_language,
                emotion_state, emotion_score, location_token
            )
            VALUES ($1::uuid, $2, $3::uuid, $4, $5, $6, $7, $8)
            ON CONFLICT (exotel_call_sid) DO UPDATE SET updated_at = NOW()
            RETURNING {self._INCIDENT_COLS}
            """,
            iid,
            req.exotel_call_sid,
            req.hospital_id,
            req.caller_phone,
            req.detected_language,
            req.emotion_state,
            req.emotion_score,
            req.location_token,
        )
        return self._row_to_incident(row)

    async def get_incident(self, incident_id_or_call_sid: str) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            SELECT {self._INCIDENT_COLS}
            FROM incidents
            WHERE id::text = $1 OR exotel_call_sid = $1
            LIMIT 1
            """,
            incident_id_or_call_sid,
        )
        return self._row_to_incident(row) if row else None

    async def get_incident_by_token(self, token: str) -> Incident | None:
        row = await self._pool.fetchrow(
            f"SELECT {self._INCIDENT_COLS} FROM incidents WHERE location_token = $1 LIMIT 1",
            token,
        )
        return self._row_to_incident(row) if row else None

    async def list_incidents(self, status: str | None = None) -> list[Incident]:
        if status:
            rows = await self._pool.fetch(
                f"""
                SELECT {self._INCIDENT_COLS}
                FROM incidents WHERE status = $1
                ORDER BY CASE triage_severity
                    WHEN 'CRITICAL' THEN 0 WHEN 'URGENT' THEN 1 WHEN 'MODERATE' THEN 2 ELSE 3 END,
                    created_at DESC
                """,
                status,
            )
        else:
            rows = await self._pool.fetch(
                f"""
                SELECT {self._INCIDENT_COLS}
                FROM incidents
                ORDER BY CASE triage_severity
                    WHEN 'CRITICAL' THEN 0 WHEN 'URGENT' THEN 1 WHEN 'MODERATE' THEN 2 ELSE 3 END,
                    created_at DESC
                """
            )
        return [self._row_to_incident(r) for r in rows]

    async def set_incident_token(self, incident_id: str, token: str) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE incidents
            SET location_token = $2,
                status = CASE WHEN status = 'CALL_ACTIVE' THEN 'LOCATING' ELSE status END,
                updated_at = NOW()
            WHERE id::text = $1 OR exotel_call_sid = $1
            RETURNING {self._INCIDENT_COLS}
            """,
            incident_id,
            token,
        )
        return self._row_to_incident(row) if row else None

    async def update_incident_triage(self, incident_id: str, patch: IncidentTriagePatch) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE incidents
            SET detected_language = COALESCE($2, detected_language),
                emotion_state = COALESCE($3, emotion_state),
                emotion_score = COALESCE($4, emotion_score),
                triage_severity = COALESCE($5, triage_severity),
                patient_count = COALESCE($6, patient_count),
                consciousness_status = COALESCE($7, consciousness_status),
                breathing_status = COALESCE($8, breathing_status),
                bleeding_status = COALESCE($9, bleeding_status),
                injury_summary = COALESCE($10, injury_summary),
                suspected_injuries = COALESCE($11::jsonb, suspected_injuries),
                hospital_prep_requirements = COALESCE($12::jsonb, hospital_prep_requirements),
                status = COALESCE($13, status),
                updated_at = NOW()
            WHERE id::text = $1 OR exotel_call_sid = $1
            RETURNING {self._INCIDENT_COLS}
            """,
            incident_id,
            patch.detected_language,
            patch.emotion_state,
            patch.emotion_score,
            patch.triage_severity.value if patch.triage_severity else None,
            patch.patient_count,
            patch.consciousness_status,
            patch.breathing_status,
            patch.bleeding_status,
            patch.injury_summary,
            json.dumps(patch.suspected_injuries) if patch.suspected_injuries is not None else None,
            json.dumps(patch.hospital_prep_requirements) if patch.hospital_prep_requirements is not None else None,
            patch.status.value if patch.status else None,
        )
        return self._row_to_incident(row) if row else None

    async def set_incident_location(
        self,
        incident_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        location_status: LocationStatus,
    ) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE incidents
            SET accident_location = ST_SetSRID(ST_MakePoint($3, $2), 4326)::geography,
                location_accuracy_m = $4,
                address_text = $5,
                location_status = $6,
                status = CASE WHEN status IN ('CALL_ACTIVE', 'LOCATING') THEN 'DISPATCHING' ELSE status END,
                updated_at = NOW()
            WHERE id::text = $1 OR exotel_call_sid = $1
            RETURNING {self._INCIDENT_COLS}
            """,
            incident_id,
            lat,
            lng,
            accuracy_m,
            address_text,
            location_status.value,
        )
        return self._row_to_incident(row) if row else None

    async def set_incident_dispatch(
        self,
        incident_id: str,
        status: IncidentStatus,
        assigned_ambulance_id: str | None = None,
        estimated_eta_seconds: int | None = None,
    ) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE incidents
            SET status = $2,
                assigned_ambulance_id = COALESCE($3::uuid, assigned_ambulance_id),
                estimated_eta_seconds = COALESCE($4, estimated_eta_seconds),
                updated_at = NOW()
            WHERE id::text = $1 OR exotel_call_sid = $1
            RETURNING {self._INCIDENT_COLS}
            """,
            incident_id,
            status.value,
            assigned_ambulance_id,
            estimated_eta_seconds,
        )
        return self._row_to_incident(row) if row else None

    async def update_prep_checklist(self, incident_id: str, updates: dict[str, bool]) -> Incident | None:
        row = await self._pool.fetchrow(
            f"""
            UPDATE incidents
            SET prep_checklist = COALESCE(prep_checklist, '{{}}'::jsonb) || $2::jsonb,
                updated_at = NOW()
            WHERE id::text = $1 OR exotel_call_sid = $1
            RETURNING {self._INCIDENT_COLS}
            """,
            incident_id,
            json.dumps(updates),
        )
        return self._row_to_incident(row) if row else None

    async def add_transcript(self, incident_id: str, req: TranscriptCreateRequest) -> TranscriptEntry:
        inc = await self.get_incident(incident_id)
        target_id = inc.id if inc else incident_id
        row = await self._pool.fetchrow(
            """
            INSERT INTO call_transcripts (
                incident_id, speaker, language, text_original, text_english, emotion_label, confidence
            )
            VALUES ($1::uuid, $2, $3, $4, $5, $6, $7)
            RETURNING id, incident_id, speaker, language, text_original, text_english, emotion_label, confidence, created_at
            """,
            target_id,
            req.speaker,
            req.language,
            req.text_original,
            req.text_english or req.text_original,
            req.emotion_label,
            req.confidence,
        )
        return TranscriptEntry(
            id=int(row["id"]),
            incident_id=str(row["incident_id"]),
            speaker=row["speaker"],
            language=row["language"] or "ta-IN",
            text_original=row["text_original"],
            text_english=row["text_english"] or "",
            emotion_label=row["emotion_label"] or "CALM_FOCUSED",
            confidence=float(row["confidence"] or 1.0),
            created_at=row["created_at"],
        )

    async def list_transcripts(self, incident_id: str) -> list[TranscriptEntry]:
        inc = await self.get_incident(incident_id)
        target_id = inc.id if inc else incident_id
        rows = await self._pool.fetch(
            """
            SELECT id, incident_id, speaker, language, text_original, text_english, emotion_label, confidence, created_at
            FROM call_transcripts WHERE incident_id = $1::uuid ORDER BY created_at ASC, id ASC
            """,
            target_id,
        )
        return [
            TranscriptEntry(
                id=int(r["id"]),
                incident_id=str(r["incident_id"]),
                speaker=r["speaker"],
                language=r["language"] or "ta-IN",
                text_original=r["text_original"],
                text_english=r["text_english"] or "",
                emotion_label=r["emotion_label"] or "CALM_FOCUSED",
                confidence=float(r["confidence"] or 1.0),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    async def create_dispatch_offer(
        self,
        incident_id: str,
        ambulance_id: str,
        distance_meters: float,
        eta_seconds: int,
    ) -> DispatchOffer:
        row = await self._pool.fetchrow(
            """
            INSERT INTO dispatch_offers (incident_id, ambulance_id, offer_status, distance_meters, eta_seconds)
            VALUES ($1::uuid, $2::uuid, 'PENDING', $3, $4)
            RETURNING id, incident_id, ambulance_id, offer_status, distance_meters, eta_seconds, offered_at, responded_at
            """,
            incident_id,
            ambulance_id,
            distance_meters,
            eta_seconds,
        )
        return self._row_to_offer(row)

    async def get_offer(self, offer_id: str) -> DispatchOffer | None:
        row = await self._pool.fetchrow(
            """
            SELECT id, incident_id, ambulance_id, offer_status, distance_meters, eta_seconds, offered_at, responded_at
            FROM dispatch_offers WHERE id = $1::uuid
            """,
            offer_id,
        )
        return self._row_to_offer(row) if row else None

    async def update_offer_status(self, offer_id: str, status: OfferStatus) -> DispatchOffer | None:
        row = await self._pool.fetchrow(
            """
            UPDATE dispatch_offers
            SET offer_status = $2, responded_at = NOW()
            WHERE id = $1::uuid
            RETURNING id, incident_id, ambulance_id, offer_status, distance_meters, eta_seconds, offered_at, responded_at
            """,
            offer_id,
            status.value,
        )
        return self._row_to_offer(row) if row else None

    async def list_offers_for_incident(self, incident_id: str) -> list[DispatchOffer]:
        rows = await self._pool.fetch(
            """
            SELECT id, incident_id, ambulance_id, offer_status, distance_meters, eta_seconds, offered_at, responded_at
            FROM dispatch_offers WHERE incident_id = $1::uuid ORDER BY offered_at ASC
            """,
            incident_id,
        )
        return [self._row_to_offer(r) for r in rows]

    async def aclose(self) -> None:
        await self._pool.close()


async def build_repository(database_url: str, seed_demo: bool = True) -> DispatchRepository:
    """Connect to PostgreSQL + PostGIS if configured and reachable; otherwise fall back to memory."""
    if not database_url:
        return InMemoryDispatchRepository(seed_demo=seed_demo)
    try:
        import asyncpg

        dsn = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10, timeout=3.0)
        return PostgresDispatchRepository(pool)
    except Exception as exc:
        logger.warning("PostgreSQL unavailable (%s); falling back to InMemoryDispatchRepository.", exc)
        return InMemoryDispatchRepository(seed_demo=seed_demo)
