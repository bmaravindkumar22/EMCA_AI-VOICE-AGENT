"""Exotel DLT-compliant SMS client (Section 6.2). Raises ProviderError when a message is not accepted."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import Settings
from app.errors import ProviderError


@dataclass
class SMSDeliveryResult:
    to_phone: str
    body: str
    message_sid: str


class ExotelSMSClient:
    """Sends the location link SMS mid-call via Exotel."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def format_sms_body(location_url: str) -> str:
        # Single SMS segment, and it must match the registered DLT template.
        return f"Emergency Ambulance: Share exact accident spot here: {location_url}"[:160]

    async def send_location_link(self, to_phone: str, location_url: str) -> SMSDeliveryResult:
        if not self.settings.exotel_sms_configured:
            raise ProviderError("exotel_sms", "Exotel credentials are not set")
        body = self.format_sms_body(location_url)
        form = {"From": self.settings.exotel_sms_sender_id, "To": to_phone, "Body": body}
        if self.settings.exotel_dlt_entity_id:
            form["DltEntityId"] = self.settings.exotel_dlt_entity_id
        if self.settings.exotel_dlt_template_id:
            form["DltTemplateId"] = self.settings.exotel_dlt_template_id

        url = (
            f"https://{self.settings.exotel_subdomain}/v1/Accounts/"
            f"{self.settings.exotel_account_sid}/Sms/send.json"
        )
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(
                    url, data=form, auth=(self.settings.exotel_api_key, self.settings.exotel_api_token)
                )
            resp.raise_for_status()
            sid = resp.json()["SMSMessage"]["Sid"]
        except httpx.HTTPStatusError as exc:
            raise ProviderError("exotel_sms", f"HTTP {exc.response.status_code} {exc.response.text[:300]}") from exc
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ProviderError("exotel_sms", f"{type(exc).__name__}: {exc}") from exc
        return SMSDeliveryResult(to_phone=to_phone, body=body, message_sid=sid)

    async def delivery_failure(self, message_sid: str) -> str:
        """Exotel accepts a message and rejects it later. Returns the reason if it failed, else ""."""
        url = (
            f"https://{self.settings.exotel_subdomain}/v1/Accounts/"
            f"{self.settings.exotel_account_sid}/SMS/Messages/{message_sid}.json"
        )
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(url, auth=(self.settings.exotel_api_key, self.settings.exotel_api_token))
            resp.raise_for_status()
            message = resp.json()["SMSMessage"]
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            raise ProviderError("exotel_sms", f"delivery status unavailable: {type(exc).__name__}") from exc
        if str(message.get("Status", "")).startswith("failed"):
            return str(message.get("DetailedStatus") or message.get("Status"))
        return ""
