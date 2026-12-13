"""FastAPI Voice Agent Server: Exotel WS, Browser Mic WS, SMS Geolocation Page, and EventBus WS."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import html
import json
import logging
import time
import urllib.parse
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from app.adapters.audio_utils import synthesize_test_audio
from app.config import Settings
from app.legacy_ws import VoiceAgentServer, _encode_ws_frame, _read_ws_frame  # noqa: F401
from app.models import AgentEvent
from app.orchestrator import TurnOutcome, VoiceOrchestrator
from app.web.location_page import render_location_page
from app.web.voice_console import render_voice_console

logger = logging.getLogger(__name__)


class LocationSubmission(BaseModel):
    """Mid-call GPS or manual landmark submission from the SMS geolocation webpage."""

    lat: float
    lng: float
    accuracy: float | None = None
    accuracy_m: float | None = None
    source: str = "gps"
    landmark_note: str = ""
    address_text: str = ""
    token: str = ""
    call_id: str = ""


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
        "audio_mp3_b64": base64.b64encode(tts.mp3_bytes).decode("ascii") if (tts and tts.mp3_bytes) else "",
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
            or session.shock_checkin_count >= 2
            or session.processing_turn
            or session.is_bot_speaking_now()
            or session.caller_currently_speaking
        ):
            continue
        # Only trigger check-in if caller has actually been silent past threshold
        has_caller_spoken = any(t.speaker == "CALLER" for t in session.transcript)
        if session.shock_checkin_count == 0:
            eff_threshold = max(threshold, 7.0) if has_caller_spoken else max(threshold, 5.0)
        else:
            eff_threshold = max(threshold * 2.5, 12.0)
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
    resolved_settings = settings or Settings.from_env()
    orch = orchestrator or VoiceOrchestrator(resolved_settings)

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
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
    async def api_diagnostics(probe: bool = True) -> dict[str, Any]:
        """Live probe of STT, LLM, TTS, and fault-tolerance fallbacks without exposing secrets."""
        from app.models import EMOTION_ADAPTATIONS, EmotionState

        result: dict[str, Any] = {
            "sarvam": {
                "configured": orch.settings.sarvam_configured,
                "stt_model": orch.settings.sarvam_stt_model,
                "tts_model": orch.settings.sarvam_tts_model,
                "llm_model": orch.settings.sarvam_llm_model,
            },
            "aws": {
                "configured": orch.settings.aws_configured,
                "region": orch.settings.aws_region,
                "bedrock_model": orch.settings.bedrock_llm_model_id,
                "bedrock_access_denied": orch.engine.bedrock._access_denied,
                "polly_access_denied": orch.polly._access_denied,
            },
            "exotel_sms": {"configured": orch.settings.exotel_sms_configured},
            "dispatch_api": {"configured": orch.settings.dispatch_api_configured},
        }
        if not probe:
            return result

        adapt = EMOTION_ADAPTATIONS[EmotionState.CALM_FOCUSED]
        tts_res = await orch.sarvam.async_synthesize_pcm("வணக்கம்", adapt, language_code="ta-IN", sample_rate=16000)
        result["sarvam"]["tts_ok"] = tts_res.provider == "sarvam_bulbul"
        result["sarvam"]["tts_provider"] = tts_res.provider
        result["sarvam"]["tts_latency_ms"] = tts_res.latency_ms
        result["sarvam"]["neural_fallback_ok"] = tts_res.provider in {"sarvam_bulbul", "edge_neural_tts"}

        if tts_res.provider == "sarvam_bulbul" and tts_res.pcm_bytes:
            stt_res = await orch.sarvam.async_transcribe_pcm(tts_res.pcm_bytes, sample_rate=16000, language_code="ta-IN")
            result["sarvam"]["stt_ok"] = bool(stt_res.transcript.strip()) and stt_res.provider != "sarvam_error"
            result["sarvam"]["stt_provider"] = stt_res.provider
            result["sarvam"]["stt_sample_transcript"] = stt_res.transcript
            result["sarvam"]["stt_latency_ms"] = stt_res.latency_ms
        else:
            result["sarvam"]["stt_ok"] = False
            result["sarvam"]["stt_provider"] = "skipped_tts_failed"

        t0 = time.perf_counter()
        llm_reply = await orch.sarvam.async_chat_completion(
            [{"role": "user", "content": "Say வணக்கம் in 2 Tamil words."}],
            max_tokens=20,
            temperature=0.0,
        )
        result["sarvam"]["llm_ok"] = bool(llm_reply)
        result["sarvam"]["llm_latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        result["sarvam"]["llm_sample"] = (llm_reply or "")[:60]

        if orch.settings.aws_configured:
            bedrock_reply = await orch.engine.bedrock.async_converse(
                "Reply with OK.", [{"role": "user", "content": "ping"}], max_tokens=10
            )
            result["aws"]["bedrock_ok"] = bool(bedrock_reply)
            result["aws"]["bedrock_access_denied"] = orch.engine.bedrock._access_denied
            polly_pcm = await orch.polly.async_synthesize_ssml_pcm(
                "Hello", adapt, language_code="en-IN", sample_rate=16000
            )
            result["aws"]["polly_ok"] = bool(polly_pcm)
            result["aws"]["polly_access_denied"] = orch.polly._access_denied
            result["aws"]["fallback_active"] = orch.engine.bedrock._access_denied or orch.polly._access_denied

        return result

    @fastapi_app.get("/", response_class=HTMLResponse)
    @fastapi_app.get("/voice-test", response_class=HTMLResponse)
    async def voice_console() -> HTMLResponse:
        return HTMLResponse(render_voice_console())

    @fastapi_app.get("/l/{token}", response_class=HTMLResponse)
    async def location_micro_page(token: str) -> HTMLResponse:
        session = orch.get_session_by_token(token)
        lang = session.triage.language if session else orch.settings.default_language
        return HTMLResponse(render_location_page(token=token, language=lang, call_found=session is not None))

    @fastapi_app.get("/api/v1/location-link/{token}")
    async def get_location_link_status(token: str) -> dict[str, Any]:
        session = orch.get_session_by_token(token)
        if session is None:
            raise HTTPException(status_code=404, detail="Unknown or expired location token")
        triage = session.triage
        return {
            "valid": True,
            "call_id": session.call_id,
            "language": triage.language,
            "location_status": triage.location_status,
            "address_text": triage.address_text,
            "latitude": triage.latitude,
            "longitude": triage.longitude,
            "assigned_ambulance": asdict(triage.assigned_ambulance) if triage.assigned_ambulance else None,
        }

    @fastapi_app.post("/api/v1/location-link/{token}")
    async def submit_location_link(token: str, body: LocationSubmission) -> dict[str, Any]:
        eff_accuracy = body.accuracy_m if body.accuracy_m is not None else (body.accuracy if body.accuracy is not None else 10.0)
        eff_address = body.address_text.strip() or body.landmark_note.strip() or "GPS Pin Location"
        try:
            outcome = await orch.async_handle_location_webhook(
                token_or_call_id=token,
                lat=body.lat,
                lng=body.lng,
                accuracy_m=eff_accuracy,
                address_text=eff_address,
                source=body.source,
                landmark_note=body.landmark_note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        session = orch.get_session_by_token(token) or orch.sessions.get(token)
        triage = session.triage if session else None
        return {
            "status": "dispatched",
            "call_id": session.call_id if session else "",
            "location_status": triage.location_status if triage else "RECEIVED",
            "address_text": triage.address_text if triage else eff_address,
            "assigned_ambulance": asdict(triage.assigned_ambulance) if (triage and triage.assigned_ambulance) else None,
            "reply": outcome.reply.text_spoken if outcome.reply else "",
            "reply_english": outcome.reply.text_english if outcome.reply else "",
            "events": [asdict(e) for e in outcome.events],
        }

    @fastapi_app.post("/webhooks/location-received")
    async def legacy_location_webhook(body: LocationSubmission) -> JSONResponse:
        token_or_id = body.token or body.call_id
        if not token_or_id:
            return JSONResponse(status_code=400, content={"error": "Missing token or call_id"})
        eff_accuracy = body.accuracy_m if body.accuracy_m is not None else (body.accuracy if body.accuracy is not None else 10.0)
        eff_address = body.address_text.strip() or body.landmark_note.strip() or "GPS Pin Location"
        try:
            outcome = await orch.async_handle_location_webhook(
                token_or_call_id=token_or_id,
                lat=body.lat,
                lng=body.lng,
                accuracy_m=eff_accuracy,
                address_text=eff_address,
                source=body.source,
                landmark_note=body.landmark_note,
            )
        except KeyError as exc:
            return JSONResponse(status_code=400, content={"error": str(exc)})
        return JSONResponse(
            status_code=200,
            content={
                "status": "dispatched",
                "reply": outcome.reply.text_spoken if outcome.reply else "",
                "events": [asdict(e) for e in outcome.events],
            },
        )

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

        try:
            while True:
                raw_text = await websocket.receive_text()
                active_call_id, outbound_frames = await orch.async_process_exotel_ws_message(
                    raw_text, active_call_id=active_call_id
                )
                if active_call_id and outcome_sub_id is None:
                    outcome_sub_id, queue = orch.subscribe_outcomes(active_call_id)
                    outcome_task = asyncio.create_task(_forward_outcomes(queue))
                    silence_task = asyncio.create_task(_silence_monitor_loop(orch, active_call_id))

                for frame in outbound_frames:
                    await websocket.send_text(frame)

                if active_call_id and active_call_id in orch.sessions and orch.sessions[active_call_id].ended:
                    break
        except WebSocketDisconnect:
            pass
        finally:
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

        async def _run_audio_turn(cid: str, pcm_bytes: bytes) -> None:
            sess = orch.sessions.get(cid)
            if sess is None:
                return
            try:
                async for part in orch.async_stream_caller_turn(cid, pcm_bytes=pcm_bytes):
                    kind = part["kind"]
                    if kind == "caller_heard":
                        a = part["assessment"]
                        await _ws_send_json(
                            {
                                "type": "caller_heard",
                                "call_id": cid,
                                "caller_transcript": part["caller_transcript"],
                                "emotion_state": a.state.value,
                                "pace": a.adaptation.pace,
                                "tone": a.adaptation.tone,
                            }
                        )
                    elif kind == "agent_chunk":
                        tts = part["tts"]
                        a = part["assessment"]
                        await _ws_send_json(
                            {
                                "type": "agent_chunk",
                                "call_id": cid,
                                "chunk_index": part["chunk_index"],
                                "text_spoken": part["text_spoken"],
                                "language": part["language"],
                                "emotion_state": a.state.value,
                                "pace": a.adaptation.pace,
                                "tone": a.adaptation.tone,
                                "tts_provider": tts.provider,
                                "sample_rate": tts.sample_rate,
                                "audio_b64": base64.b64encode(tts.pcm_bytes).decode("ascii") if tts.pcm_bytes else "",
                                "audio_mp3_b64": base64.b64encode(tts.mp3_bytes).decode("ascii") if tts.mp3_bytes else "",
                            }
                        )
                    elif kind == "agent_done":
                        outcome = part["outcome"]
                        await _ws_send_json(
                            _serialize_voice_outcome(
                                outcome,
                                cid,
                                sess.sample_rate,
                                extra={"streamed": True, "audio_b64": ""},
                            )
                        )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Streaming voice turn failed for %s: %s", cid, exc)

        async def _run_text_turn(cid: str, text: str, pcm_bytes: bytes) -> None:
            sess = orch.sessions.get(cid)
            if sess is None:
                return
            try:
                outcome = await orch.async_process_caller_turn(
                    cid,
                    transcript_text=text,
                    pcm_bytes=pcm_bytes,
                )
                await _ws_send_json(_serialize_voice_outcome(outcome, cid, sess.sample_rate))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Text voice turn failed for %s: %s", cid, exc)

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
                        caller_phone=str(msg.get("caller_phone") or "+919840099108"),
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
                    pcm_b64 = str(msg.get("pcm_b64") or "")
                    pcm_bytes = base64.b64decode(pcm_b64) if pcm_b64 else b""
                    session.caller_currently_speaking = False
                    session.last_caller_activity_monotonic = time.monotonic()
                    if pcm_bytes:
                        await _cancel_task(active_turn_task)
                        active_turn_task = asyncio.create_task(_run_audio_turn(call_id, pcm_bytes))
                elif mtype == "text_turn":
                    text = str(msg.get("text") or "").strip()
                    profile = str(msg.get("profile") or "auto")
                    session.caller_currently_speaking = False
                    session.last_caller_activity_monotonic = time.monotonic()
                    pcm_bytes = (
                        synthesize_test_audio(profile, duration_s=1.6, sample_rate=session.sample_rate)
                        if profile in {"calm", "anxious", "panic", "silent"}
                        else b""
                    )
                    await _cancel_task(active_turn_task)
                    active_turn_task = asyncio.create_task(_run_text_turn(call_id, text, pcm_bytes))
                elif mtype == "silence_tick":
                    secs = float(msg.get("seconds") or 4.2)
                    outcome = await orch.async_process_silence_tick(
                        call_id,
                        silence_seconds=secs,
                        publish_outcome=False,
                    )
                    await _ws_send_json(
                        _serialize_voice_outcome(outcome, call_id, session.sample_rate)
                    )
                elif mtype == "barge_in":
                    await _cancel_task(active_turn_task)
                    active_turn_task = None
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
