"""Exotel Bidirectional Media Streaming WebSocket protocol adapter (Section 6.1)."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any

from app.adapters.audio_utils import chunk_pcm_320


@dataclass
class ExotelInboundEvent:
    """Normalized Exotel inbound WebSocket frame."""

    event: str  # connected | start | media | dtmf | stop
    stream_sid: str = ""
    call_sid: str = ""
    caller_phone: str = ""
    sample_rate: int = 8000
    payload_bytes: bytes = b""
    dtmf_digit: str = ""
    raw: dict[str, Any] | None = None


def parse_exotel_message(raw_message: str) -> ExotelInboundEvent:
    """Parse an inbound JSON message from Exotel Voicebot Applet."""
    data = json.loads(raw_message)
    event = data.get("event", "")
    stream_sid = data.get("stream_sid") or data.get("streamSid") or ""

    if event == "start":
        start_obj = data.get("start", {})
        media_fmt = start_obj.get("media_format", {})
        sample_rate = int(media_fmt.get("sample_rate", 8000))
        call_sid = start_obj.get("call_sid") or data.get("call_sid") or stream_sid
        caller = start_obj.get("from") or start_obj.get("caller")
        if not call_sid or not caller:
            raise ValueError("Exotel start event is missing call_sid or caller number")
        return ExotelInboundEvent(
            event="start",
            stream_sid=stream_sid,
            call_sid=call_sid,
            caller_phone=caller,
            sample_rate=sample_rate,
            raw=data,
        )

    if event == "media":
        media_obj = data.get("media", {})
        payload_b64 = media_obj.get("payload", "")
        pcm = base64.b64decode(payload_b64) if payload_b64 else b""
        return ExotelInboundEvent(
            event="media",
            stream_sid=stream_sid,
            payload_bytes=pcm,
            raw=data,
        )

    if event == "dtmf":
        digit = data.get("dtmf", {}).get("digit", "")
        return ExotelInboundEvent(
            event="dtmf",
            stream_sid=stream_sid,
            dtmf_digit=digit,
            raw=data,
        )

    return ExotelInboundEvent(event=event or "unknown", stream_sid=stream_sid, raw=data)


def build_exotel_media_frames(stream_sid: str, pcm_bytes: bytes, chunk_size: int = 3200) -> list[str]:
    """Encode PCM16 audio into Exotel JSON media events in 320-byte-aligned chunks."""
    frames: list[str] = []
    for chunk in chunk_pcm_320(pcm_bytes, chunk_size=chunk_size):
        msg = {
            "event": "media",
            "stream_sid": stream_sid,
            "media": {
                "payload": base64.b64encode(chunk).decode("ascii"),
            },
        }
        frames.append(json.dumps(msg))
    return frames


def build_exotel_clear_frame(stream_sid: str) -> str:
    """Build Exotel 'clear' event to flush outbound audio buffer immediately on barge-in."""
    return json.dumps({"event": "clear", "stream_sid": stream_sid})
