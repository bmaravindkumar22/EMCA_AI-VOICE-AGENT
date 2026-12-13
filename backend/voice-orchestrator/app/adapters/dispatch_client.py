"""Optional async HTTP client bridging Voice Orchestrator events & triage to Core Dispatch API."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import Settings
from app.models import TranscriptEntry, TriageRecord

logger = logging.getLogger(__name__)


class DispatchApiClient:
    """Forwards call incidents, triage slots, transcripts, and GPS locations to dispatch-api."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client

    @property
    def enabled(self) -> bool:
        return self.settings.dispatch_api_configured

    @property
    def base_url(self) -> str:
        return self.settings.dispatch_api_url.strip().rstrip("/")

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(2.5, connect=1.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def create_incident(self, record: TriageRecord) -> bool:
        if not self.enabled:
            return False
        try:
            resp = await self._get_client().post(
                f"{self.base_url}/api/v1/incidents",
                json={
                    "id": record.incident_id,
                    "exotel_call_sid": record.exotel_call_sid,
                    "caller_phone": record.caller_phone,
                    "detected_language": record.language,
                    "emotion_state": record.emotion_state.value,
                    "emotion_score": record.emotion_score,
                    "location_token": record.location_token,
                },
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.debug("Dispatch API create_incident skipped (%s)", exc)
            return False

    async def attach_token(self, call_id: str, token: str) -> bool:
        if not self.enabled or not token:
            return False
        try:
            resp = await self._get_client().post(
                f"{self.base_url}/api/v1/incidents/{call_id}/token",
                json={"token": token},
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.debug("Dispatch API attach_token skipped (%s)", exc)
            return False

    async def patch_triage(self, record: TriageRecord) -> bool:
        if not self.enabled:
            return False
        try:
            resp = await self._get_client().patch(
                f"{self.base_url}/api/v1/incidents/{record.exotel_call_sid}/triage",
                json={
                    "detected_language": record.language,
                    "emotion_state": record.emotion_state.value,
                    "emotion_score": record.emotion_score,
                    "triage_severity": record.triage_severity.value,
                    "patient_count": record.patient_count or 1,
                    "consciousness_status": record.consciousness_status,
                    "breathing_status": record.breathing_status,
                    "bleeding_status": record.bleeding_status,
                    "injury_summary": record.injury_summary,
                    "suspected_injuries": record.suspected_injuries,
                    "hospital_prep_requirements": record.hospital_prep_requirements,
                },
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.debug("Dispatch API patch_triage skipped (%s)", exc)
            return False

    async def append_transcript(self, call_id: str, entry: TranscriptEntry) -> bool:
        if not self.enabled:
            return False
        try:
            resp = await self._get_client().post(
                f"{self.base_url}/api/v1/incidents/{call_id}/transcripts",
                json={
                    "speaker": entry.speaker,
                    "language": entry.language,
                    "text_original": entry.text_original,
                    "text_english": entry.text_english,
                    "emotion_label": entry.emotion_label,
                    "confidence": entry.confidence,
                },
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.debug("Dispatch API append_transcript skipped (%s)", exc)
            return False

    async def submit_location(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        source: str = "gps",
        landmark_note: str = "",
    ) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        try:
            resp = await self._get_client().post(
                f"{self.base_url}/api/v1/location-link/{token_or_call_id}",
                json={
                    "lat": lat,
                    "lng": lng,
                    "accuracy_m": accuracy_m,
                    "source": source,
                    "landmark_note": landmark_note,
                    "address_text": address_text,
                    "wait_for_dispatch": False,
                },
            )
            if resp.status_code < 400:
                return resp.json()
        except Exception as exc:
            logger.debug("Dispatch API submit_location skipped (%s)", exc)
        return None
