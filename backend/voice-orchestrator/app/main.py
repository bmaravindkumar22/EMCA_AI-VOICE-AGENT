"""FastAPI Voice Agent Server: Exotel WS, Browser Mic WS, SMS Geolocation Page, and EventBus WS."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import html
import json
import logging
import os
import time
import urllib.parse
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

from app.config import Settings
from app.auth import AuthMiddleware
from app.errors import ProviderError
from app.models import AgentEvent
from app.orchestrator import TurnOutcome, VoiceOrchestrator

logger = logging.getLogger("emca")

WEB_DIR = Path(__file__).resolve().parent / "web"
LOCATION_WEB_DIR = Path(
    os.getenv("LOCATION_WEB_DIR")
    or Path(__file__).resolve().parents[min(3, len(Path(__file__).resolve().parents) - 1)]
    / "frontend" / "sms-location-web"
)


class LocationSubmission(BaseModel):
    """Mid-call GPS or manual landmark submission from the SMS geolocation webpage."""

    lat: float
    lng: float
    accuracy: float | None = None
    accuracy_m: float | None = None
    source: str = "gps"
    landmark_note: str = ""
    address_text: str = ""


class EndCallRequest(BaseModel):
    reason: str = Field(default="caller_completed")


class DispatchNotifyRequest(BaseModel):
    incident_id: str = ""
    call_sid: str = ""
    offer_id: str = ""
    ambulance_id: str
    vehicle_number: str
    ambulance_type: str = "ALS"
    driver_name: str = ""
    driver_phone: str = ""
    distance_meters: float = 0.0
    eta_seconds: int = 300
    eta_minutes: int | None = None


def _serialize_voice_outcome(
    outcome: TurnOutcome,
    call_id: str,
    sample_rate: int,
    msg_type: str = "agent_reply",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    reply = outcome.reply
    tts = outcome.tts
    assessment = outcome.assessment
    payload: dict[str, Any] = {
        "type": msg_type,
        "call_id": call_id,
        "caller_transcript": outcome.caller_transcript,
        "text_spoken": reply.text_spoken if reply else "",
        "text_english": reply.text_english if reply else "",
        "language": reply.language if reply else "ta-IN",
        "emotion_state": assessment.state.value if assessment else (reply.emotion_state.value if reply else "CALM_FOCUSED"),
        "pace": reply.pace if reply else 1.0,
        "tone": reply.tone if reply else "warm_efficient",
        "llm_provider": reply.llm_provider if reply else "",
        "tts_provider": tts.provider if tts else "",
        "sample_rate": tts.sample_rate if tts else sample_rate,
        "audio_b64": base64.b64encode(tts.pcm_bytes).decode("ascii") if (tts and tts.pcm_bytes) else "",
        "barge_in_triggered": outcome.barge_in_triggered,
    }
    if extra:
        payload.update(extra)
    return payload


async def _silence_monitor_loop(orchestrator: VoiceOrchestrator, call_id: str) -> None:
    """Detect genuine caller silence during a live call and trigger a gentle SHOCK_SILENT check-in."""
    threshold = orchestrator.settings.shock_silence_threshold_seconds
    while True:
        await asyncio.sleep(0.5)
        session = orchestrator.sessions.get(call_id)
        if session is None or session.ended:
            return
        if (
            session.shock_checked_in
            or session.triage.closing
            or session.to_desk
            or session.shock_checkin_count >= 2
            or session.processing_turn
            or session.is_bot_speaking_now()
            or session.caller_currently_speaking
        ):
            continue
        # Only trigger check-in if caller has actually been silent past threshold
        has_caller_spoken = any(t.speaker == "CALLER" for t in session.transcript)
        if session.shock_checkin_count == 0:
            eff_threshold = max(threshold, 16.0) if has_caller_spoken else max(threshold, 9.0)
        else:
            eff_threshold = max(threshold * 2.5, 25.0)
        elapsed = session.silence_elapsed_seconds()
        if elapsed >= eff_threshold:
            try:
                await orchestrator.async_process_silence_tick(
                    call_id=call_id,
                    silence_seconds=round(elapsed, 2),
                    publish_outcome=True,
                )
            except Exception as exc:
                logger.warning("Silence monitor check-in failed for %s: %s", call_id, exc)


async def _cancel_task(task: asyncio.Task[Any] | None) -> None:
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task


def create_app(
    settings: Settings | None = None,
    orchestrator: VoiceOrchestrator | None = None,
) -> FastAPI:
    """Create and configure the FastAPI Emotion-Assisted Voice Agent application."""
    from_environment = settings is None and orchestrator is None
    resolved_settings = settings or Settings.from_env()
    orch = orchestrator or VoiceOrchestrator(resolved_settings)

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        if from_environment:
            resolved_settings.require_runtime()
        fastapi_app.state.orchestrator = orch
        try:
            yield
        finally:
            await orch.aclose()

    fastapi_app = FastAPI(
        title="Emotion-Assisted Emergency Medical Voice Agent",
        version="0.2.0",
        lifespan=lifespan,
    )
    fastapi_app.state.orchestrator = orch
    fastapi_app.add_middleware(AuthMiddleware, settings=resolved_settings)

    @fastapi_app.post("/api/v1/auth/login")
    async def login(request: Request) -> Response:
        """Accounts live in dispatch-api; the test console signs in through here."""
        base = orch.settings.dispatch_api_url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(f"{base}/api/v1/auth/login", content=await request.body(),
                                         headers={"Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            logger.error("Sign-in failed, dispatch API unreachable: %s", type(exc).__name__)
            raise HTTPException(status_code=502, detail="Cannot reach the dispatch server") from exc
        return Response(content=resp.content, status_code=resp.status_code, media_type="application/json")

    @fastapi_app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "active_calls": sum(1 for s in orch.sessions.values() if not s.ended),
            "total_sessions": len(orch.sessions),
            "default_language": orch.settings.default_language,
            "public_base_url": orch.settings.public_base_url,
            "providers": {
                "sarvam": orch.settings.sarvam_configured,
                "exotel_sms": orch.settings.exotel_sms_configured,
                "aws": orch.settings.aws_configured,
            },
        }

    @fastapi_app.get("/api/v1/diagnostics")
    async def api_diagnostics() -> dict[str, Any]:
        """Call every live provider once and report the real result."""
        from app.models import EMOTION_ADAPTATIONS, EmotionState

        adapt = EMOTION_ADAPTATIONS[EmotionState.CALM_FOCUSED]
        ping = [{"role": "user", "content": "Reply with OK."}]

        async def check(call: Any) -> dict[str, Any]:
            started = time.perf_counter()
            try:
                await call
            except ProviderError as exc:
                logger.error("Diagnostics: %s", exc)
                return {"ok": False, "error": str(exc)}
            return {"ok": True, "latency_ms": round((time.perf_counter() - started) * 1000)}

        async def speech_to_text() -> None:
            audio = await orch.sarvam.async_synthesize_pcm("வணக்கம்", adapt, "ta-IN", 16000)
            await orch.sarvam.async_transcribe_pcm(audio.pcm_bytes, 16000, "ta-IN")

        async def dispatch_health() -> None:
            await orch.dispatch_client._send("GET", "/health", {})

        results = await asyncio.gather(
            check(orch.sarvam.async_synthesize_pcm("வணக்கம்", adapt, "ta-IN", 16000)),
            check(speech_to_text()),
            check(orch.sarvam.async_chat_completion(ping)),
            check(orch.engine.bedrock.async_converse("Reply with OK.", ping, max_tokens=10)),
            check(orch.polly.async_synthesize_ssml_pcm("Hello", adapt, language_code="en-IN", sample_rate=16000)),
            check(dispatch_health()),
        )
        names = ["Sarvam voice", "Sarvam speech-to-text", "Sarvam LLM", "Bedrock Nova", "Amazon Polly", "Dispatch API"]
        return {"services": dict(zip(names, results))}

    @fastapi_app.get("/", response_class=HTMLResponse)
    @fastapi_app.get("/voice-test", response_class=HTMLResponse)
    async def voice_console() -> FileResponse:
        return FileResponse(WEB_DIR / "voice_console.html")

    @fastapi_app.get("/l/{token}", response_class=HTMLResponse)
    async def location_micro_page(token: str) -> FileResponse:
        return FileResponse(LOCATION_WEB_DIR / "index.html")

    @fastapi_app.get("/src/{name}")
    async def location_asset(name: str) -> FileResponse:
        if name not in {"main.js", "style.css", "ambulance.svg"}:
            raise HTTPException(status_code=404)
        return FileResponse(LOCATION_WEB_DIR / "src" / name)

    @fastapi_app.get("/api/v1/location-link/{token}")
    async def get_location_link_status(token: str) -> dict[str, Any]:
        session = orch.get_session_by_token(token)
        # dispatch-api holds the trip, so the link keeps working after the call and after a restart.
        case: dict[str, Any] = {}
        try:
            case = await orch.dispatch_client.location_link(token)
        except ProviderError as exc:
            unknown = "HTTP 404" in str(exc)
            if not unknown:
                logger.error("Tracking unavailable: %s", exc)
                raise HTTPException(status_code=502, detail="Tracking is unavailable right now") from exc
            if session is None:
                raise HTTPException(status_code=404, detail="Unknown or expired location token") from exc
        triage = session.triage if session else None
        return {
            "valid": True,
            "language": triage.language if triage else case.get("language"),
            "location_status": case.get("location_status") or (triage.location_status if triage else "PENDING"),
            "address_text": case.get("address_text") or (triage.address_text if triage else ""),
            "tracking": case.get("tracking"),
        }

    @fastapi_app.post("/api/v1/location-link/{token}")
    async def submit_location_link(token: str, body: LocationSubmission) -> dict[str, Any]:
        accuracy = body.accuracy_m if body.accuracy_m is not None else (body.accuracy or 0.0)
        address = body.address_text.strip() or body.landmark_note.strip() or f"{body.lat:.5f}, {body.lng:.5f}"
        try:
            outcome = await orch.async_handle_location_webhook(
                token_or_call_id=token, lat=body.lat, lng=body.lng, accuracy_m=accuracy,
                address_text=address, source=body.source, landmark_note=body.landmark_note,
            )
        except KeyError as exc:
            # The call is no longer held here (server restarted); dispatch-api still knows the link.
            try:
                await orch.dispatch_client.submit_location(
                    token_or_call_id=token, lat=body.lat, lng=body.lng, accuracy_m=accuracy,
                    address_text=address, source=body.source, landmark_note=body.landmark_note,
                )
            except ProviderError as failed:
                if "HTTP 404" in str(failed):
                    raise HTTPException(status_code=404, detail="Unknown or expired location link") from exc
                raise HTTPException(status_code=502, detail="Location not saved. Call the emergency number again.") from failed
            return {"status": "received"}
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail="Location not saved. Stay on the call and tell us where you are.") from exc

        session = orch.get_session_by_token(token) or orch.sessions[token]
        return {
            "status": "received",
            "call_id": session.call_id,
            "location_status": session.triage.location_status,
            "address_text": session.triage.address_text,
            "assigned_ambulance": None,
            "reply": outcome.reply.text_spoken if outcome.reply else "",
        }

    @fastapi_app.post("/api/v1/webhooks/exotel/sms-status")
    async def exotel_sms_status(request: Request) -> dict[str, Any]:
        ctype = request.headers.get("content-type", "")
        raw_body = (await request.body()).decode("utf-8", errors="replace")
        if "application/json" in ctype:
            payload = dict(json.loads(raw_body)) if raw_body.strip() else {}
        else:
            parsed = urllib.parse.parse_qs(raw_body, keep_blank_values=True)
            payload = {k: v[0] if v else "" for k, v in parsed.items()}
        sms_sid = str(payload.get("SmsSid") or payload.get("Sid") or "")
        status = str(payload.get("Status") or "unknown")
        to_phone = str(payload.get("To") or "")
        for sess in orch.sessions.values():
            if to_phone and sess.caller_phone.endswith(to_phone[-10:]):
                orch.event_bus.publish(
                    AgentEvent(
                        event_type="sms.delivery_receipt",
                        call_id=sess.call_id,
                        payload={"sms_sid": sms_sid, "status": status, "to": to_phone},
                    )
                )
        return {"status": "received", "sms_sid": sms_sid, "delivery_status": status}

    @fastapi_app.api_route("/api/v1/exotel/fallback", methods=["GET", "POST"])
    async def exotel_human_fallback() -> Response:
        """Fail-safe Exotel XML bridging caller directly to human ER desk (Section 16)."""
        phone = html.escape(orch.settings.hospital_fallback_phone)
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<Response>"
            "<Say>Connecting you directly to our emergency trauma desk.</Say>"
            f"<Dial>{phone}</Dial>"
            "</Response>"
        )
        return Response(content=xml, media_type="application/xml")

    @fastapi_app.get("/api/v1/exotel/next")
    async def exotel_next_step(CallSid: str = "") -> Response:  # noqa: N803 - Exotel's parameter name
        """For a Passthru applet after the Voicebot: 302 means the call is finished, 200 means ring the desk."""
        session = orch.sessions.get(CallSid)
        done = session is not None and session.hangup.is_set() and not session.handoff.is_set()
        return Response(status_code=302 if done else 200)

    @fastapi_app.get("/sessions")
    @fastapi_app.get("/api/v1/sessions")
    async def list_sessions() -> dict[str, Any]:
        sessions_out: dict[str, Any] = {}
        for cid, sess in orch.sessions.items():
            sessions_out[cid] = {
                "triage": asdict(sess.triage),
                "answer_latency_ms": sess.answer_latency_ms,
                "transcript_count": len(sess.transcript),
                "ended": sess.ended,
            }
        return {"sessions": sessions_out}

    @fastapi_app.get("/api/v1/sessions/{call_id}")
    async def get_session_detail(call_id: str) -> dict[str, Any]:
        sess = orch.sessions.get(call_id)
        if sess is None:
            raise HTTPException(status_code=404, detail=f"Unknown call_id: {call_id}")
        return {
            "call_id": sess.call_id,
            "ended": sess.ended,
            "answer_latency_ms": sess.answer_latency_ms,
            "triage": asdict(sess.triage),
            "transcript": [asdict(t) for t in sess.transcript],
            "events": [asdict(e) for e in sess.events],
        }

    @fastapi_app.post("/api/v1/sessions/{call_id}/end")
    async def end_session(call_id: str, _: EndCallRequest | None = None) -> dict[str, Any]:
        if call_id not in orch.sessions:
            raise HTTPException(status_code=404, detail=f"Unknown call_id: {call_id}")
        orch.end_call(call_id)
        return {"status": "ended", "call_id": call_id}

    @fastapi_app.post("/api/v1/sessions/{call_id}/dispatch-notify")
    async def dispatch_notify(call_id: str, body: DispatchNotifyRequest) -> dict[str, Any]:
        if call_id not in orch.sessions:
            raise HTTPException(status_code=404, detail=f"Unknown call_id: {call_id}")
        outcome = await orch.async_notify_dispatch_assigned(call_id, body.model_dump())
        return {
            "status": "notified",
            "call_id": call_id,
            "reply": outcome.reply.text_spoken if outcome.reply else "",
            "reply_english": outcome.reply.text_english if outcome.reply else "",
            "assigned_ambulance": asdict(orch.sessions[call_id].triage.assigned_ambulance)
            if orch.sessions[call_id].triage.assigned_ambulance
            else None,
        }

    @fastapi_app.websocket("/ws/exotel")
    async def exotel_websocket(websocket: WebSocket) -> None:
        await websocket.accept()
        active_call_id: str | None = None
        outcome_sub_id: str | None = None
        outcome_task: asyncio.Task[None] | None = None
        silence_task: asyncio.Task[None] | None = None

        async def _forward_outcomes(queue: asyncio.Queue[TurnOutcome]) -> None:
            while True:
                outcome = await queue.get()
                for frame in outcome.outbound_exotel_frames:
                    await websocket.send_text(frame)

        receive_task: asyncio.Task[str] | None = None
        handoff_task: asyncio.Task[Any] | None = None
        hangup_task: asyncio.Task[Any] | None = None
        try:
            while True:
                receive_task = receive_task or asyncio.create_task(websocket.receive_text())
                waiting = {receive_task} | {t for t in (handoff_task, hangup_task) if t}
                done, _ = await asyncio.wait(waiting, return_when=asyncio.FIRST_COMPLETED)
                if handoff_task in done:
                    logger.warning("Call %s: closing the stream so the desk takes over", active_call_id)
                    await websocket.close(code=1000)
                    break
                if hangup_task in done:
                    logger.info("Call %s: wound up, closing the stream", active_call_id)
                    await websocket.close(code=1000)
                    break
                raw_text, receive_task = receive_task.result(), None
                active_call_id, outbound_frames = await orch.async_process_exotel_ws_message(
                    raw_text, active_call_id=active_call_id
                )
                if active_call_id and outcome_sub_id is None:
                    outcome_sub_id, queue = orch.subscribe_outcomes(active_call_id)
                    outcome_task = asyncio.create_task(_forward_outcomes(queue))
                    silence_task = asyncio.create_task(_silence_monitor_loop(orch, active_call_id))
                    handoff_task = asyncio.create_task(orch.sessions[active_call_id].handoff.wait())
                    hangup_task = asyncio.create_task(orch.sessions[active_call_id].hangup.wait())

                for frame in outbound_frames:
                    await websocket.send_text(frame)

                if active_call_id and active_call_id in orch.sessions and orch.sessions[active_call_id].ended:
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await _cancel_task(receive_task)
            await _cancel_task(handoff_task)
            await _cancel_task(hangup_task)
            await _cancel_task(silence_task)
            await _cancel_task(outcome_task)
            if outcome_sub_id:
                orch.unsubscribe_outcomes(outcome_sub_id)
            if active_call_id and active_call_id in orch.sessions and not orch.sessions[active_call_id].ended:
                orch.end_call(active_call_id)

    @fastapi_app.websocket("/ws/voice")
    async def browser_voice_websocket(websocket: WebSocket) -> None:
        await websocket.accept()
        call_id: str | None = None
        outcome_sub_id: str | None = None
        outcome_task: asyncio.Task[None] | None = None
        silence_task: asyncio.Task[None] | None = None
        active_turn_task: asyncio.Task[None] | None = None
        ws_send_lock = asyncio.Lock()

        async def _ws_send_json(payload: dict[str, Any]) -> None:
            async with ws_send_lock:
                await websocket.send_json(payload)

        async def _forward_voice_outcomes(cid: str, queue: asyncio.Queue[TurnOutcome]) -> None:
            while True:
                outcome = await queue.get()
                sess = orch.sessions.get(cid)
                sr = sess.sample_rate if sess else orch.settings.sample_rate
                await _ws_send_json(_serialize_voice_outcome(outcome, cid, sr, msg_type="agent_reply"))

        async def _run_turn(cid: str, **turn: Any) -> None:
            outcome = await orch.async_process_caller_turn(cid, **turn)
            sess = orch.sessions[cid]
            await _ws_send_json(_serialize_voice_outcome(outcome, cid, sess.sample_rate))

        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                mtype = msg.get("type", "")

                if mtype == "start":
                    if call_id is not None:
                        continue
                    session, start_outcome = await orch.async_start_call(
                        call_id=msg.get("call_id"),
                        caller_phone=str(msg.get("caller_phone") or ""),
                        sample_rate=int(msg.get("sample_rate") or orch.settings.sample_rate),
                        language=str(msg.get("language") or orch.settings.default_language),
                        lock_language=bool(msg.get("lock_language", False)),
                    )
                    call_id = session.call_id
                    if start_outcome.tts and start_outcome.tts.pcm_bytes:
                        session.client_playback_active = True
                    outcome_sub_id, queue = orch.subscribe_outcomes(call_id)
                    outcome_task = asyncio.create_task(_forward_voice_outcomes(call_id, queue))
                    silence_task = asyncio.create_task(_silence_monitor_loop(orch, call_id))
                    await _ws_send_json(
                        _serialize_voice_outcome(
                            start_outcome,
                            call_id,
                            session.sample_rate,
                            msg_type="started",
                            extra={"answer_latency_ms": session.answer_latency_ms},
                        )
                    )
                    continue

                if call_id is None or call_id not in orch.sessions:
                    await _ws_send_json({"type": "error", "detail": "Call session not started"})
                    continue

                session = orch.sessions[call_id]

                if mtype == "caller_speaking":
                    session.caller_currently_speaking = True
                    session.caller_speaking_started_monotonic = time.monotonic()
                    session.last_caller_activity_monotonic = time.monotonic()
                    session.shock_checked_in = False
                elif mtype == "audio_utterance":
                    pcm_bytes = base64.b64decode(str(msg.get("pcm_b64") or ""))
                    session.caller_currently_speaking = False
                    session.last_caller_activity_monotonic = time.monotonic()
                    if pcm_bytes:
                        active_turn_task = orch._spawn(_run_turn(call_id, pcm_bytes=pcm_bytes))
                elif mtype == "text_turn":
                    text = str(msg.get("text") or "").strip()
                    session.caller_currently_speaking = False
                    session.last_caller_activity_monotonic = time.monotonic()
                    if text:
                        active_turn_task = orch._spawn(_run_turn(call_id, transcript_text=text))
                elif mtype == "barge_in":
                    session.mark_bot_playback_done()
                    session.caller_currently_speaking = True
                    session.caller_speaking_started_monotonic = time.monotonic()
                    session.last_caller_activity_monotonic = time.monotonic()
                    session.shock_checked_in = False
                    orch._emit(
                        session,
                        [
                            AgentEvent(
                                event_type="barge_in.detected",
                                call_id=call_id,
                                payload={"stream_sid": session.stream_sid, "source": "browser_client"},
                            )
                        ],
                    )
                    await _ws_send_json({"type": "clear", "call_id": call_id})
                elif mtype == "playback_ended":
                    session.mark_bot_playback_done()
                    session.last_caller_activity_monotonic = time.monotonic()
                elif mtype == "stop":
                    await _cancel_task(active_turn_task)
                    orch.end_call(call_id)
                    await _ws_send_json({"type": "ended", "call_id": call_id})
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await _cancel_task(active_turn_task)
            await _cancel_task(silence_task)
            await _cancel_task(outcome_task)
            if outcome_sub_id:
                orch.unsubscribe_outcomes(outcome_sub_id)
            if call_id and call_id in orch.sessions and not orch.sessions[call_id].ended:
                orch.end_call(call_id)

    @fastapi_app.websocket("/ws/events")
    @fastapi_app.websocket("/ws/hospital/{hospital_id}")
    async def event_stream_websocket(
        websocket: WebSocket,
        call_id: str | None = Query(default=None),
        hospital_id: str | None = None,
    ) -> None:
        await websocket.accept()
        sub_id, queue = orch.event_bus.subscribe(call_id=call_id)
        recv_task: asyncio.Task[Any] | None = None
        queue_task: asyncio.Task[Any] | None = None
        try:
            # Replay existing events for targeted call_id so late-joining dashboards catch up immediately
            if call_id and call_id in orch.sessions:
                for ev in orch.sessions[call_id].events:
                    await websocket.send_json(asdict(ev))

            recv_task = asyncio.create_task(websocket.receive())
            while True:
                queue_task = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait(
                    {recv_task, queue_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if recv_task in done:
                    await _cancel_task(queue_task)
                    msg = recv_task.result()
                    if msg.get("type") == "websocket.disconnect":
                        break
                    recv_task = asyncio.create_task(websocket.receive())
                if queue_task in done:
                    ev_payload = queue_task.result()
                    await websocket.send_json(ev_payload)
        except WebSocketDisconnect:
            pass
        finally:
            await _cancel_task(recv_task)
            await _cancel_task(queue_task)
            orch.event_bus.unsubscribe(sub_id)

    return fastapi_app


app = create_app()
