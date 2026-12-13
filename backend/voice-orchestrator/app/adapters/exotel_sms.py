"""Exotel DLT-compliant SMS API client with local simulation fallback (Section 6.2)."""

from __future__ import annotations

import base64
import json
import secrets
import urllib.parse
import urllib.request
from dataclasses import dataclass

from app.config import Settings


@dataclass
class SMSDeliveryResult:
    success: bool
    mode: str  # "exotel_live" | "local_simulated"
    to_phone: str
    body: str
    message_sid: str
    error: str = ""


class ExotelSMSClient:
    """Sends <160-char DLT-registered location SMS mid-call via Exotel."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def format_sms_body(location_url: str, language: str = "ta-IN") -> str:
        # Keep strictly under 160 characters for single-segment delivery in low-signal areas
        if language.startswith("ta"):
            body = f"Emergency Ambulance: Share exact accident spot here: {location_url}"
        else:
            body = f"Emergency Ambulance: Share exact accident spot here: {location_url}"
        return body[:160]

    def send_location_link(
        self,
        to_phone: str,
        location_url: str,
        language: str = "ta-IN",
    ) -> SMSDeliveryResult:
        body = self.format_sms_body(location_url, language)

        if not self.settings.exotel_sms_configured:
            return SMSDeliveryResult(
                success=True,
                mode="local_simulated",
                to_phone=to_phone,
                body=body,
                message_sid=f"sim_sms_{secrets.token_hex(6)}",
            )

        url = (
            f"https://{self.settings.exotel_subdomain}/v1/Accounts/"
            f"{self.settings.exotel_account_sid}/Sms/send.json"
        )
        form = {
            "From": self.settings.exotel_sms_sender_id or "HOSPEM",
            "To": to_phone,
            "Body": body,
        }
        if self.settings.exotel_dlt_entity_id:
            form["DltEntityId"] = self.settings.exotel_dlt_entity_id
        if self.settings.exotel_dlt_template_id:
            form["DltTemplateId"] = self.settings.exotel_dlt_template_id

        encoded = urllib.parse.urlencode(form).encode("utf-8")
        creds = f"{self.settings.exotel_api_key}:{self.settings.exotel_api_token}".encode("utf-8")
        auth_header = base64.b64encode(creds).decode("ascii")

        req = urllib.request.Request(
            url,
            data=encoded,
            headers={
                "Authorization": f"Basic {auth_header}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                sid = resp_json.get("SMSMessage", {}).get("Sid", "exotel_sent")
                return SMSDeliveryResult(
                    success=True,
                    mode="exotel_live",
                    to_phone=to_phone,
                    body=body,
                    message_sid=sid,
                )
        except Exception as exc:
            return SMSDeliveryResult(
                success=False,
                mode="exotel_live",
                to_phone=to_phone,
                body=body,
                message_sid="",
                error=str(exc),
            )
