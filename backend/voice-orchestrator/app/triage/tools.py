"""Triage tools used during a call: send_location_sms and upsert_triage_record."""

from __future__ import annotations

import secrets
from typing import Any

from app.adapters.exotel_sms import ExotelSMSClient, SMSDeliveryResult
from app.config import Settings
from app.models import TriageRecord, TriageSeverity


class TriageToolRegistry:
    """Stateful tool executor backing a live Voice Orchestrator instance."""

    def __init__(self, settings: Settings, sms_client: ExotelSMSClient | None = None) -> None:
        self.settings = settings
        self.sms_client = sms_client or ExotelSMSClient(settings)
        self.records: dict[str, TriageRecord] = {}
        self.token_to_call_id: dict[str, str] = {}
        self.sms_history: list[SMSDeliveryResult] = []

    def register_record(self, record: TriageRecord) -> TriageRecord:
        self.records[record.exotel_call_sid] = record
        return record

    async def send_location_sms(self, call_id: str, caller_phone: str) -> str:
        """Send the location link SMS. State changes only if Exotel accepts the message."""
        record = self.records[call_id]
        if record.sms_sent and record.location_url:
            return record.location_url

        if not record.location_token:
            token = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")[:8]
            record.location_token = token
            record.location_url = f"{self.settings.public_base_url.rstrip('/')}/l/{token}"
            self.token_to_call_id[token] = call_id

        result = await self.sms_client.send_location_link(caller_phone, record.location_url)
        self.sms_history.append(result)
        record.sms_sent = True
        if record.status == "CALL_ACTIVE":
            record.status = "LOCATING"
        return record.location_url

    def upsert_triage_record(self, call_id: str, updates: dict[str, Any]) -> TriageRecord:
        """Tool: Continuously update medical triage details, severity, and hospital prep tags."""
        record = self.records[call_id]

        if "consciousness_status" in updates and updates["consciousness_status"]:
            record.consciousness_status = updates["consciousness_status"]
        if "breathing_status" in updates and updates["breathing_status"]:
            record.breathing_status = updates["breathing_status"]
        if "bleeding_status" in updates and updates["bleeding_status"]:
            new_bleed = updates["bleeding_status"]
            # Never downgrade an already confirmed HEAVY bleeding status to MODERATE/NONE on a generic follow-up mention
            if not (record.bleeding_status == "HEAVY" and new_bleed in {"MODERATE", "NONE"}):
                record.bleeding_status = new_bleed
        if "patient_count" in updates and updates["patient_count"] is not None:
            record.patient_count = int(updates["patient_count"])
        if "patient_demographics" in updates and updates["patient_demographics"]:
            record.patient_demographics = updates["patient_demographics"]
        if updates.get("area_name"):
            record.area_name = str(updates["area_name"])
        if "spoken_landmark" in updates and updates["spoken_landmark"]:
            record.spoken_landmark = updates["spoken_landmark"]

        for injury in updates.get("suspected_injuries", []):
            if injury not in record.suspected_injuries:
                record.suspected_injuries.append(injury)

        for hazard in updates.get("hazards", []):
            if hazard not in record.hazards:
                record.hazards.append(hazard)

        # Recompute triage severity & hospital prep requirements
        critical_signals = (
            record.breathing_status == "NOT_BREATHING"
            or (record.patient_count or 0) >= 3
            or record.consciousness_status == "UNCONSCIOUS"
            or record.bleeding_status == "HEAVY"
            or any(i in {"HEAD_TRAUMA", "CHEST_PAIN", "CARDIAC_ARREST", "STROKE"} for i in record.suspected_injuries)
        )
        urgent_signals = (
            record.bleeding_status == "MODERATE"
            or record.breathing_status == "LABORED"
            or bool(record.suspected_injuries)
            or bool(record.hazards)
        )

        if critical_signals:
            record.triage_severity = TriageSeverity.CRITICAL
        elif urgent_signals:
            record.triage_severity = TriageSeverity.URGENT
        elif record.consciousness_status == "CONSCIOUS" and record.breathing_status == "BREATHING":
            record.triage_severity = TriageSeverity.MODERATE

        prep: list[str] = []
        if record.triage_severity == TriageSeverity.CRITICAL:
            prep.append("Trauma Bay 1")
        if record.breathing_status in {"NOT_BREATHING", "LABORED"} or record.consciousness_status == "UNCONSCIOUS":
            prep.append("Airway / Crash Cart")
        if record.bleeding_status == "HEAVY":
            prep.append("Ask blood bank for O negative")
        if "HEAD_TRAUMA" in record.suspected_injuries:
            prep.extend(["CT Scan Standby", "Neuro Consult"])
        if "STROKE" in record.suspected_injuries:
            prep.extend(["Stroke Team Alert", "CT Scan Standby"])
        if "FRACTURE" in record.suspected_injuries:
            prep.append("Orthopedic On-Call")
        if "CHEST_PAIN" in record.suspected_injuries or "CARDIAC_ARREST" in record.suspected_injuries:
            prep.append("Cath Lab / Cardiology Alert")
        record.hospital_prep_requirements = list(dict.fromkeys(prep))

        parts = []
        if record.suspected_injuries:
            parts.append(", ".join(record.suspected_injuries))
        if record.bleeding_status != "UNKNOWN":
            parts.append(f"bleeding={record.bleeding_status}")
        if record.consciousness_status != "UNKNOWN":
            parts.append(f"consciousness={record.consciousness_status}")
        if record.breathing_status != "UNKNOWN":
            parts.append(f"breathing={record.breathing_status}")
        if record.patient_count is not None:
            parts.append(f"patients={record.patient_count}")
        record.injury_summary = "; ".join(parts)

        return record
