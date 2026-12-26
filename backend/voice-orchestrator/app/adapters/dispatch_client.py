"""HTTP client from the voice agent to dispatch-api. Every failure raises ProviderError."""

from __future__ import annotations

from typing import Any

import httpx

from app.config import Settings
from app.errors import ProviderError
from app.models import TranscriptEntry, TriageRecord


class DispatchApiClient:
    """Sends incidents, triage, transcripts and GPS locations to dispatch-api."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self._client = client

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(8.0, connect=2.0))
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()

    async def _send(self, method: str, path: str, payload: dict[str, Any] | None, timeout: float = 8.0) -> dict[str, Any]:
        base = self.settings.dispatch_api_url.strip().rstrip("/")
        if not base:
            raise ProviderError("dispatch_api", "DISPATCH_API_URL is not set")
        try:
            resp = await self._get_client().request(
                method, f"{base}{path}", json=payload, timeout=timeout, headers={"X-Service-Key": self.settings.service_key}
            )
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as exc:
            raise ProviderError("dispatch_api", f"{path}: HTTP {exc.response.status_code} {exc.response.text[:200]}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError("dispatch_api", f"{path}: {type(exc).__name__}: {exc}") from exc

    async def create_incident(self, record: TriageRecord) -> None:
        await self._send(
            "POST",
            "/api/v1/incidents",
            {
                "id": record.incident_id,
                "exotel_call_sid": record.exotel_call_sid,
                "caller_phone": record.caller_phone,
                "detected_language": record.language,
                "emotion_state": record.emotion_state.value,
                "emotion_score": record.emotion_score,
                "location_token": record.location_token,
            },
        )

    async def attach_token(self, call_id: str, token: str) -> None:
        await self._send("POST", f"/api/v1/incidents/{call_id}/token", {"token": token})

    async def patch_triage(self, record: TriageRecord) -> None:
        await self._send(
            "PATCH",
            f"/api/v1/incidents/{record.exotel_call_sid}/triage",
            {
                "detected_language": record.language,
                "emotion_state": record.emotion_state.value,
                "emotion_score": record.emotion_score,
                "triage_severity": record.triage_severity.value,
                "patient_count": record.patient_count,
                "consciousness_status": record.consciousness_status,
                "breathing_status": record.breathing_status,
                "bleeding_status": record.bleeding_status,
                "injury_summary": record.injury_summary,
                "suspected_injuries": record.suspected_injuries,
                "hospital_prep_requirements": record.hospital_prep_requirements,
            },
        )

    async def append_transcript(self, call_id: str, entry: TranscriptEntry) -> None:
        await self._send(
            "POST",
            f"/api/v1/incidents/{call_id}/transcripts",
            {
                "speaker": entry.speaker,
                "language": entry.language,
                "text_original": entry.text_original,
                "text_english": entry.text_english,
                "emotion_label": entry.emotion_label,
                "confidence": entry.confidence,
            },
        )

    async def locate_landmark(self, call_id: str, landmark: str, area: str = "") -> dict[str, Any]:
        """Ask dispatch-api to place the incident from a spoken landmark and send an ambulance."""
        return await self._send("POST", f"/api/v1/incidents/{call_id}/locate", {"landmark": landmark, "area": area}, timeout=30.0)

    async def location_link(self, token: str) -> dict[str, Any]:
        """The case behind a caller's link, including where the ambulance is."""
        return await self._send("GET", f"/api/v1/location-link/{token}", None)

    async def submit_location(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        source: str = "gps",
        landmark_note: str = "",
    ) -> dict[str, Any]:
        return await self._send(
            "POST",
            f"/api/v1/location-link/{token_or_call_id}",
            {
                "lat": lat,
                "lng": lng,
                "accuracy_m": accuracy_m,
                "source": source,
                "landmark_note": landmark_note,
                "address_text": address_text,
                "wait_for_dispatch": False,
            },
        )
