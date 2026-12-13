"""Legacy pure-stdlib asyncio HTTP + Exotel WebSocket server (kept for CLI self-test compatibility)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import struct
from dataclasses import asdict
from typing import Any

from app.config import Settings
from app.orchestrator import VoiceOrchestrator

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


async def _read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    """Decode one RFC 6455 WebSocket frame from an asyncio StreamReader."""
    try:
        header = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None

    b1, b2 = header[0], header[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F

    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]

    mask_key = await reader.readexactly(4) if masked else b""
    payload = await reader.readexactly(length) if length > 0 else b""
    if masked and payload:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _encode_ws_frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Encode a server-to-client unmasked RFC 6455 WebSocket frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n <= 125:
        header.append(n)
    elif n <= 65535:
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    return bytes(header) + payload


class VoiceAgentServer:
    """Lightweight asyncio HTTP + WebSocket server for Exotel Voicebot & location webhooks."""

    def __init__(self, orchestrator: VoiceOrchestrator | None = None) -> None:
        self.orchestrator = orchestrator or VoiceOrchestrator(Settings.from_env())
        self.server: asyncio.AbstractServer | None = None

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw_head = await reader.readuntil(b"\r\n\r\n")
        except Exception:
            writer.close()
            return

        lines = raw_head.decode("utf-8", errors="replace").split("\r\n")
        if not lines or " " not in lines[0]:
            writer.close()
            return

        method, path, *_ = lines[0].split(" ")
        path = path.split("?", 1)[0]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if headers.get("upgrade", "").lower() == "websocket" and path == "/ws/exotel":
            await self._handle_exotel_ws(reader, writer, headers)
            return

        content_length = int(headers.get("content-length", "0"))
        body_bytes = await reader.readexactly(content_length) if content_length > 0 else b""
        status_code, resp_obj = self._handle_http_route(method, path, body_bytes)

        body = json.dumps(resp_obj, ensure_ascii=False, default=str).encode("utf-8")
        reason = "OK" if status_code == 200 else ("Bad Request" if status_code == 400 else "Not Found")
        resp = (
            f"HTTP/1.1 {status_code} {reason}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("utf-8") + body
        writer.write(resp)
        await writer.drain()
        writer.close()

    def _handle_http_route(self, method: str, path: str, body_bytes: bytes) -> tuple[int, dict[str, Any]]:
        if method == "GET" and path == "/health":
            return 200, {
                "status": "ok",
                "active_calls": len(self.orchestrator.sessions),
                "default_language": self.orchestrator.settings.default_language,
            }

        if method == "GET" and path == "/sessions":
            sessions_out = {}
            for cid, sess in self.orchestrator.sessions.items():
                sessions_out[cid] = {
                    "triage": asdict(sess.triage),
                    "answer_latency_ms": sess.answer_latency_ms,
                    "transcript_count": len(sess.transcript),
                }
            return 200, {"sessions": sessions_out}

        if method == "POST" and path == "/webhooks/location-received":
            try:
                data = json.loads(body_bytes.decode("utf-8"))
                token_or_id = data.get("token") or data.get("call_id") or ""
                outcome = self.orchestrator.handle_location_webhook(
                    token_or_call_id=token_or_id,
                    lat=float(data["lat"]),
                    lng=float(data["lng"]),
                    accuracy_m=float(data.get("accuracy_m", 10.0)),
                    address_text=str(data.get("address_text", "GPS Pin Location")),
                )
                return 200, {
                    "status": "dispatched",
                    "reply": outcome.reply.text_spoken if outcome.reply else "",
                    "events": [asdict(e) for e in outcome.events],
                }
            except Exception as exc:
                return 400, {"error": str(exc)}

        return 404, {"error": f"Route not found: {method} {path}"}

    async def _handle_exotel_ws(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        headers: dict[str, str],
    ) -> None:
        ws_key = headers.get("sec-websocket-key", "")
        accept_raw = hashlib.sha1((ws_key + _WS_GUID).encode("utf-8")).digest()
        accept_val = base64.b64encode(accept_raw).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept_val}\r\n\r\n"
        ).encode("utf-8")
        writer.write(handshake)
        await writer.drain()

        active_call_id: str | None = None
        try:
            while True:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # close
                    writer.write(_encode_ws_frame(b"", opcode=0x8))
                    await writer.drain()
                    break
                if opcode == 0x9:  # ping
                    writer.write(_encode_ws_frame(payload, opcode=0xA))
                    await writer.drain()
                    continue
                if opcode == 0x1:  # text JSON frame from Exotel
                    raw_text = payload.decode("utf-8", errors="replace")
                    active_call_id, outbound_frames = await self.orchestrator.async_process_exotel_ws_message(
                        raw_text, active_call_id=active_call_id
                    )
                    for out_msg in outbound_frames:
                        writer.write(_encode_ws_frame(out_msg.encode("utf-8"), opcode=0x1))
                    await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self, host: str = "127.0.0.1", port: int = 8080) -> tuple[str, int]:
        self.server = await asyncio.start_server(self.handle_client, host, port)
        sock = self.server.sockets[0]
        actual_host, actual_port = sock.getsockname()[:2]
        return str(actual_host), int(actual_port)

    async def serve_forever(self, host: str = "127.0.0.1", port: int = 8080) -> None:
        actual_host, actual_port = await self.start(host, port)
        print(f"Exotel Voice Orchestrator listening on ws://{actual_host}:{actual_port}/ws/exotel")
        print(f"Health:   http://{actual_host}:{actual_port}/health")
        print(f"Webhook:  POST http://{actual_host}:{actual_port}/webhooks/location-received")
        assert self.server is not None
        async with self.server:
            await self.server.serve_forever()
