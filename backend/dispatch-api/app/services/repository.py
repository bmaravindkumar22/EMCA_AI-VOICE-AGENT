"""Dispatch & Medical data repository (PostgreSQL + PostGIS via asyncpg, no substitute storage)."""

from __future__ import annotations

import json
import uuid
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
)


class DispatchRepository(Protocol):
    async def get_user(self, username: str) -> dict[str, Any] | None: ...

    async def save_user(self, username: str, password_hash: str, role: str, ambulance_id: str | None) -> None: ...

    async def delete_user(self, username: str) -> None: ...

    async def set_push_token(self, username: str, push_token: str) -> None: ...

    async def push_token_for_ambulance(self, ambulance_id: str) -> str | None: ...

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


class PostgresDispatchRepository:
    """PostgreSQL + PostGIS repository backed by asyncpg connection pool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def get_user(self, username: str) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            "SELECT username, password_hash, role, ambulance_id::text FROM users WHERE username = $1", username
        )
        return dict(row) if row else None

    async def save_user(self, username: str, password_hash: str, role: str, ambulance_id: str | None) -> None:
        await self._pool.execute(
            """INSERT INTO users (username, password_hash, role, ambulance_id) VALUES ($1, $2, $3, $4::uuid)
               ON CONFLICT (username) DO UPDATE SET password_hash = $2, role = $3, ambulance_id = $4::uuid""",
            username, password_hash, role, ambulance_id,
        )

    async def delete_user(self, username: str) -> None:
        await self._pool.execute("DELETE FROM users WHERE username = $1", username)

    async def set_push_token(self, username: str, push_token: str) -> None:
        # A phone belongs to one driver at a time.
        await self._pool.execute("UPDATE users SET push_token = NULL WHERE push_token = $1", push_token)
        await self._pool.execute("UPDATE users SET push_token = $2 WHERE username = $1", username, push_token)

    async def push_token_for_ambulance(self, ambulance_id: str) -> str | None:
        return await self._pool.fetchval(
            "SELECT push_token FROM users WHERE ambulance_id = $1::uuid AND push_token IS NOT NULL LIMIT 1",
            ambulance_id,
        )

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


async def build_repository(database_url: str) -> DispatchRepository:
    """Connect to PostgreSQL + PostGIS. Startup fails if the database cannot be reached."""
    import asyncpg

    dsn = database_url.replace("postgresql+asyncpg://", "postgresql://", 1)
    # statement_cache_size=0 keeps Supabase's transaction pooler working.
    pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=10, timeout=10.0, statement_cache_size=0)
    await pool.fetchval("SELECT PostGIS_Version()")
    return PostgresDispatchRepository(pool)
