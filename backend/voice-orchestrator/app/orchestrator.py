"""Main Emotion-Assisted Emergency Call Orchestrator (Section 4, 5, 6, 7)."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from app.adapters.audio_utils import SimpleVAD
from app.adapters.aws_nova_sonic import AWSNovaSonicAdapter
from app.adapters.aws_transcribe_polly import AWSTranscribePollyAdapter
from app.adapters.dispatch_client import DispatchApiClient
from app.adapters.exotel_ws import (
    build_exotel_clear_frame,
    build_exotel_media_frames,
    parse_exotel_message,
)
from app.adapters.sarvam_stt_tts import SarvamSpeechAdapter, TTSOutput
from app.config import Settings
from app.emotion.distress_detector import DistressDetector
from app.models import (
    AgentEvent,
    AmbulanceAllocation,
    EmotionAssessment,
    TranscriptEntry,
    TriageRecord,
)
from app.triage.engine import AgentReply, TriageConversationEngine
from app.triage.tools import TriageToolRegistry


@dataclass
class TurnOutcome:
    """Result of handling an audio window, caller turn, or location webhook."""

    reply: AgentReply | None = None
    assessment: EmotionAssessment | None = None
    tts: TTSOutput | None = None
    outbound_exotel_frames: list[str] = field(default_factory=list)
    barge_in_triggered: bool = False
    events: list[AgentEvent] = field(default_factory=list)
    caller_transcript: str = ""


@dataclass
class CallSession:
    """In-memory live state for a single active emergency phone call."""

    call_id: str
    stream_sid: str
    caller_phone: str
    sample_rate: int
    triage: TriageRecord
    detector: DistressDetector
    vad: SimpleVAD
    audio_buffer: bytearray = field(default_factory=bytearray)
    audio_buffer_has_voice: bool = False
    transcript: list[TranscriptEntry] = field(default_factory=list)
    events: list[AgentEvent] = field(default_factory=list)
    bot_speaking: bool = False
    bot_speaking_until_monotonic: float = 0.0
    client_playback_active: bool = False
    caller_currently_speaking: bool = False
    caller_speaking_started_monotonic: float = 0.0
    answer_latency_ms: float = 0.0
    started_at_monotonic: float = field(default_factory=time.monotonic)
    last_caller_activity_monotonic: float = field(default_factory=time.monotonic)
    last_shock_checkin_monotonic: float = 0.0
    shock_checked_in: bool = False
    shock_checkin_count: int = 0
    processing_turn: bool = False
    ended: bool = False

    def mark_bot_speaking(
        self,
        pcm_bytes: bytes,
        sample_rate: int | None = None,
        client_playback: bool = False,
    ) -> None:
        sr = sample_rate or self.sample_rate
        duration_s = len(pcm_bytes) / max(1, sr * 2)
        self.bot_speaking = True
        self.bot_speaking_until_monotonic = time.monotonic() + max(0.3, duration_s)
        if client_playback:
            self.client_playback_active = True

    def mark_bot_playback_done(self) -> None:
        self.bot_speaking = False
        self.client_playback_active = False
        self.bot_speaking_until_monotonic = 0.0

    def is_bot_speaking_now(self) -> bool:
        if not self.bot_speaking:
            return False
        now = time.monotonic()
        if self.client_playback_active:
            # Allow extra headroom for network + AudioContext buffering until browser sends playback_ended
            if self.bot_speaking_until_monotonic > 0.0 and now >= self.bot_speaking_until_monotonic + 6.0:
                self.bot_speaking = False
                self.client_playback_active = False
                return False
            return True
        if self.bot_speaking_until_monotonic > 0.0 and now >= self.bot_speaking_until_monotonic:
            self.bot_speaking = False
            return False
        return True

    def silence_elapsed_seconds(self) -> float:
        if self.processing_turn or self.is_bot_speaking_now():
            return 0.0
        now = time.monotonic()
        if self.caller_currently_speaking:
            if (now - self.caller_speaking_started_monotonic) < 18.0:
                return 0.0
            self.caller_currently_speaking = False
        baseline = max(
            self.last_caller_activity_monotonic,
            self.bot_speaking_until_monotonic,
            self.last_shock_checkin_monotonic,
        )
        return max(0.0, now - baseline)


class EventBus:
    """In-process async pub/sub bus for real-time call, emotion, transcript, and dispatch events."""

    def __init__(self) -> None:
        self._subscribers: dict[str, tuple[str | None, asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(self, call_id: str | None = None) -> tuple[str, asyncio.Queue[dict[str, Any]]]:
        sub_id = uuid.uuid4().hex
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers[sub_id] = (call_id, queue)
        return sub_id, queue

    def unsubscribe(self, sub_id: str) -> None:
        self._subscribers.pop(sub_id, None)

    def publish(self, event: AgentEvent) -> None:
        payload = asdict(event)
        for target_call_id, queue in list(self._subscribers.values()):
            if target_call_id is not None and target_call_id != event.call_id:
                continue
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass


class VoiceOrchestrator:
    """Coordinates Exotel/Browser audio streams, dual-signal emotion detection, SMS, and ambulance dispatch."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings.from_env()
        self.tools = TriageToolRegistry(self.settings)
        self.sarvam = SarvamSpeechAdapter(self.settings)
        self.engine = TriageConversationEngine(self.settings, self.tools, sarvam_adapter=self.sarvam)
        self.nova_sonic = AWSNovaSonicAdapter(self.settings)
        self.polly = AWSTranscribePollyAdapter(self.settings)
        self.dispatch_client = DispatchApiClient(self.settings)
        self.sessions: dict[str, CallSession] = {}
        self.event_bus = EventBus()
        self._outcome_listeners: dict[str, tuple[str, asyncio.Queue[TurnOutcome]]] = {}
        self._bg_sync_tasks: set[asyncio.Task[Any]] = set()
        self._dispatch_init_tasks: dict[str, asyncio.Task[bool]] = {}

    def subscribe_outcomes(self, call_id: str) -> tuple[str, asyncio.Queue[TurnOutcome]]:
        sub_id = uuid.uuid4().hex
        queue: asyncio.Queue[TurnOutcome] = asyncio.Queue(maxsize=64)
        self._outcome_listeners[sub_id] = (call_id, queue)
        return sub_id, queue

    def unsubscribe_outcomes(self, sub_id: str) -> None:
        self._outcome_listeners.pop(sub_id, None)

    def _publish_outcome(self, call_id: str, outcome: TurnOutcome) -> None:
        for target_call_id, queue in list(self._outcome_listeners.values()):
            if target_call_id != call_id:
                continue
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(outcome)
            except asyncio.QueueFull:
                pass

    async def aclose(self) -> None:
        for task in list(self._bg_sync_tasks):
            if not task.done():
                task.cancel()
        self._bg_sync_tasks.clear()
        await self.sarvam.aclose()
        await self.dispatch_client.aclose()

    def _schedule_dispatch_sync(self, coro: Any) -> None:
        if not self.dispatch_client.enabled:
            coro.close()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            coro.close()
            return
        task = loop.create_task(coro)
        self._bg_sync_tasks.add(task)
        task.add_done_callback(self._bg_sync_tasks.discard)

    def _emit(self, session: CallSession, events: list[AgentEvent]) -> None:
        for ev in events:
            session.events.append(ev)
            self.event_bus.publish(ev)

    def _create_session(
        self,
        call_id: str | None,
        caller_phone: str,
        stream_sid: str | None,
        sample_rate: int | None,
        language: str | None,
        lock_language: bool = False,
    ) -> tuple[CallSession, AgentReply, EmotionAssessment]:
        cid = call_id or f"call-{uuid.uuid4().hex[:8]}"
        ssid = stream_sid or f"stream-{uuid.uuid4().hex[:8]}"
        sr = sample_rate or self.settings.sample_rate
        lang = language or self.settings.default_language

        record = TriageRecord(
            incident_id=str(uuid.uuid4()),
            exotel_call_sid=cid,
            caller_phone=caller_phone,
            language=lang,
            lock_language=lock_language,
        )
        self.tools.register_record(record)

        session = CallSession(
            call_id=cid,
            stream_sid=ssid,
            caller_phone=caller_phone,
            sample_rate=sr,
            triage=record,
            detector=DistressDetector(
                sample_rate=sr,
                shock_silence_threshold_s=self.settings.shock_silence_threshold_seconds,
            ),
            vad=SimpleVAD(),
        )
        self.sessions[cid] = session
        greeting = self.engine.initial_greeting(record)
        assessment = session.detector.assess(pcm_bytes=b"", transcript_text="")
        return session, greeting, assessment

    def _finalize_start_call(
        self,
        session: CallSession,
        greeting: AgentReply,
        assessment: EmotionAssessment,
        tts: TTSOutput,
        t0: float,
    ) -> TurnOutcome:
        outbound = build_exotel_media_frames(session.stream_sid, tts.pcm_bytes)
        session.answer_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        session.mark_bot_speaking(tts.pcm_bytes, sample_rate=tts.sample_rate)
        session.transcript.append(
            TranscriptEntry(
                speaker="AGENT",
                language=greeting.language,
                text_original=greeting.text_spoken,
                text_english=greeting.text_english,
                emotion_label=greeting.emotion_state.value,
                confidence=1.0,
            )
        )
        created_event = AgentEvent(
            event_type="incident.created",
            call_id=session.call_id,
            payload={
                "incident_id": session.triage.incident_id,
                "caller_phone": session.caller_phone,
                "language": session.triage.language,
                "answer_latency_ms": session.answer_latency_ms,
                "greeting": greeting.text_spoken,
                "greeting_english": greeting.text_english,
                "tts_provider": tts.provider,
            },
        )
        self._emit(session, [created_event])
        return TurnOutcome(
            reply=greeting,
            assessment=assessment,
            tts=tts,
            outbound_exotel_frames=outbound,
            events=[created_event],
        )

    def start_call(
        self,
        call_id: str | None = None,
        caller_phone: str = "+919876543210",
        stream_sid: str | None = None,
        sample_rate: int | None = None,
        language: str | None = None,
        lock_language: bool = False,
    ) -> tuple[CallSession, TurnOutcome]:
        """Answer an Exotel call synchronously in <1s with an immediate emotion-aware greeting."""
        t0 = time.perf_counter()
        session, greeting, assessment = self._create_session(
            call_id, caller_phone, stream_sid, sample_rate, language, lock_language=lock_language
        )
        tts = self._synthesize_for_session(session, greeting.text_spoken, assessment)
        return session, self._finalize_start_call(session, greeting, assessment, tts, t0)

    async def _run_after_init(self, call_id: str, fn: Any) -> None:
        init_task = self._dispatch_init_tasks.get(call_id)
        if init_task is not None and not init_task.done():
            try:
                await init_task
            except Exception:
                pass
        await fn()

    def _schedule_call_sync(self, call_id: str, fn: Any) -> None:
        if not self.dispatch_client.enabled:
            return
        self._schedule_dispatch_sync(self._run_after_init(call_id, fn))

    async def async_start_call(
        self,
        call_id: str | None = None,
        caller_phone: str = "+919876543210",
        stream_sid: str | None = None,
        sample_rate: int | None = None,
        language: str | None = None,
        lock_language: bool = False,
    ) -> tuple[CallSession, TurnOutcome]:
        """Non-blocking call answer with immediate emotion-aware greeting."""
        t0 = time.perf_counter()
        session, greeting, assessment = self._create_session(
            call_id, caller_phone, stream_sid, sample_rate, language, lock_language=lock_language
        )
        tts = await self._async_synthesize_for_session(session, greeting.text_spoken, assessment)
        outcome = self._finalize_start_call(session, greeting, assessment, tts, t0)
        if self.dispatch_client.enabled:
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self.dispatch_client.create_incident(session.triage))
                self._dispatch_init_tasks[session.call_id] = task
                self._bg_sync_tasks.add(task)
                task.add_done_callback(self._bg_sync_tasks.discard)
            except RuntimeError:
                pass
        return session, outcome

    def _pre_assess_turn(
        self,
        session: CallSession,
        pcm_bytes: bytes,
        effective_text: str,
        trailing_silence_s: float,
    ) -> tuple[EmotionAssessment, list[AgentEvent], list[str], bool]:
        events: list[AgentEvent] = []
        outbound_frames: list[str] = []
        barge_in = False

        if pcm_bytes and session.is_bot_speaking_now() and session.vad.is_speech(pcm_bytes):
            barge_in = True
            session.mark_bot_playback_done()
            outbound_frames.append(build_exotel_clear_frame(session.stream_sid))
            events.append(
                AgentEvent(
                    event_type="barge_in.detected",
                    call_id=session.call_id,
                    payload={"stream_sid": session.stream_sid},
                )
            )

        if effective_text.strip() or (pcm_bytes and session.vad.is_speech(pcm_bytes)):
            session.last_caller_activity_monotonic = time.monotonic()
            session.shock_checked_in = False

        prev_state = session.triage.emotion_state
        assessment = session.detector.assess(
            pcm_bytes=pcm_bytes,
            transcript_text=effective_text,
            trailing_silence_s=trailing_silence_s,
            sample_rate=session.sample_rate,
        )
        session.triage.emotion_state = assessment.state
        session.triage.emotion_score = assessment.combined_distress_score

        if assessment.state != prev_state or assessment.reasons:
            events.append(
                AgentEvent(
                    event_type="incident.emotion_updated",
                    call_id=session.call_id,
                    payload={
                        "previous_state": prev_state.value,
                        "emotion_state": assessment.state.value,
                        "confidence": assessment.confidence,
                        "score": assessment.combined_distress_score,
                        "pace": assessment.adaptation.pace,
                        "tone": assessment.adaptation.tone,
                        "reasons": assessment.reasons,
                        "acoustic": asdict(assessment.acoustic),
                    },
                )
            )

        if effective_text.strip():
            session.transcript.append(
                TranscriptEntry(
                    speaker="CALLER",
                    language=session.triage.language,
                    text_original=effective_text,
                    text_english=effective_text,
                    emotion_label=assessment.state.value,
                    confidence=assessment.confidence,
                )
            )
            events.append(
                AgentEvent(
                    event_type="transcript.delta",
                    call_id=session.call_id,
                    payload={
                        "speaker": "CALLER",
                        "language": session.triage.language,
                        "text_original": effective_text,
                        "text_english": effective_text,
                        "emotion_state": assessment.state.value,
                    },
                )
            )

        return assessment, events, outbound_frames, barge_in

    def _finalize_caller_turn(
        self,
        session: CallSession,
        reply: AgentReply,
        assessment: EmotionAssessment,
        tts: TTSOutput,
        events: list[AgentEvent],
        outbound_frames: list[str],
        barge_in: bool,
        caller_transcript: str = "",
    ) -> TurnOutcome:
        outbound_frames.extend(build_exotel_media_frames(session.stream_sid, tts.pcm_bytes))
        session.mark_bot_speaking(tts.pcm_bytes, sample_rate=tts.sample_rate)

        session.transcript.append(
            TranscriptEntry(
                speaker="AGENT",
                language=reply.language,
                text_original=reply.text_spoken,
                text_english=reply.text_english,
                emotion_label=reply.emotion_state.value,
                confidence=assessment.confidence,
            )
        )
        events.append(
            AgentEvent(
                event_type="transcript.delta",
                call_id=session.call_id,
                payload={
                    "speaker": "AGENT",
                    "language": reply.language,
                    "text_original": reply.text_spoken,
                    "text_english": reply.text_english,
                    "emotion_state": reply.emotion_state.value,
                    "pace": reply.pace,
                    "tone": reply.tone,
                    "llm_provider": reply.llm_provider,
                    "tts_provider": tts.provider,
                },
            )
        )

        for tc in reply.tool_calls:
            ev_type = "sms.sent" if tc.startswith("send_location_sms") else "incident.triage_updated"
            events.append(
                AgentEvent(
                    event_type=ev_type,
                    call_id=session.call_id,
                    payload={
                        "tool_call": tc,
                        "triage_severity": session.triage.triage_severity.value,
                        "hospital_prep": session.triage.hospital_prep_requirements,
                        "location_url": session.triage.location_url,
                        "location_token": session.triage.location_token,
                        "triage": asdict(session.triage),
                    },
                )
            )

        self._emit(session, events)

        if self.dispatch_client.enabled:
            tok = session.triage.location_token
            sms_sent = any(tc.startswith("send_location_sms") for tc in reply.tool_calls)
            caller_entry = (
                next((e for e in reversed(session.transcript) if e.speaker == "CALLER"), None)
                if caller_transcript.strip()
                else None
            )
            agent_entry = session.transcript[-1]

            async def _sync_turn() -> None:
                if sms_sent and tok:
                    await self.dispatch_client.attach_token(session.call_id, tok)
                if caller_entry is not None:
                    await self.dispatch_client.append_transcript(session.call_id, caller_entry)
                await self.dispatch_client.append_transcript(session.call_id, agent_entry)
                await self.dispatch_client.patch_triage(session.triage)

            self._schedule_call_sync(session.call_id, _sync_turn)

        return TurnOutcome(
            reply=reply,
            assessment=assessment,
            tts=tts,
            outbound_exotel_frames=outbound_frames,
            barge_in_triggered=barge_in,
            events=events,
            caller_transcript=caller_transcript,
        )

    def process_caller_turn(
        self,
        call_id: str,
        transcript_text: str = "",
        pcm_bytes: bytes = b"",
        trailing_silence_s: float = 0.0,
    ) -> TurnOutcome:
        """Analyze caller audio + text synchronously and respond empathetically."""
        session = self.sessions[call_id]
        effective_text = transcript_text
        if not effective_text and pcm_bytes and self.settings.sarvam_configured:
            effective_text = self.sarvam.transcribe_pcm(
                pcm_bytes,
                sample_rate=session.sample_rate,
                language_code=session.triage.language,
            )

        assessment, events, outbound_frames, barge_in = self._pre_assess_turn(
            session, pcm_bytes, effective_text, trailing_silence_s
        )
        reply = self.engine.handle_caller_turn(session.triage, effective_text, assessment)
        tts = self._synthesize_for_session(session, reply.text_spoken, assessment)
        return self._finalize_caller_turn(
            session, reply, assessment, tts, events, outbound_frames, barge_in, caller_transcript=effective_text
        )

    async def async_process_caller_turn(
        self,
        call_id: str,
        transcript_text: str = "",
        pcm_bytes: bytes = b"",
        trailing_silence_s: float = 0.0,
    ) -> TurnOutcome:
        """Non-blocking caller turn: async Sarvam STT -> async LLM/Triage -> async Sarvam/Polly TTS."""
        session = self.sessions[call_id]
        session.processing_turn = True
        try:
            effective_text = transcript_text
            if not effective_text and pcm_bytes and self.settings.sarvam_configured:
                stt_res = await self.sarvam.async_transcribe_pcm(
                    pcm_bytes,
                    sample_rate=session.sample_rate,
                    language_code=session.triage.language,
                )
                effective_text = stt_res.transcript
                if not session.triage.lock_language and stt_res.language_code and stt_res.language_code in {"ta-IN", "hi-IN"}:
                    session.triage.language = stt_res.language_code

            assessment, events, outbound_frames, barge_in = self._pre_assess_turn(
                session, pcm_bytes, effective_text, trailing_silence_s
            )
            reply = await self.engine.async_handle_caller_turn(session.triage, effective_text, assessment)
            tts = await self._async_synthesize_for_session(session, reply.text_spoken, assessment)
            return self._finalize_caller_turn(
                session, reply, assessment, tts, events, outbound_frames, barge_in, caller_transcript=effective_text
            )
        finally:
            session.processing_turn = False
            session.caller_currently_speaking = False
            session.last_caller_activity_monotonic = time.monotonic()

    async def async_stream_caller_turn(
        self,
        call_id: str,
        transcript_text: str = "",
        pcm_bytes: bytes = b"",
        trailing_silence_s: float = 0.0,
    ):
        """Stream STT -> immediate emotion update -> clause-by-clause LLM+TTS for human latency."""
        session = self.sessions[call_id]
        session.processing_turn = True
        try:
            effective_text = transcript_text
            stt_provider = ""
            if not effective_text and pcm_bytes and self.settings.sarvam_configured:
                stt_res = await self.sarvam.async_transcribe_pcm(
                    pcm_bytes,
                    sample_rate=session.sample_rate,
                    language_code=session.triage.language,
                )
                stt_provider = stt_res.provider
                effective_text = stt_res.transcript
                if (
                    not session.triage.lock_language
                    and effective_text.strip()
                    and stt_res.language_code
                    and stt_res.language_code in {"ta-IN", "hi-IN"}
                ):
                    session.triage.language = stt_res.language_code

            if not effective_text.strip() and pcm_bytes:
                if not session.vad.is_speech(pcm_bytes):
                    return
                if self.settings.sarvam_configured:
                    if stt_provider != "sarvam_error":
                        # STT succeeded on ambient noise with no spoken words; avoid repeating a prompt
                        return
                    # STT API failed/timed out -> emit fault-tolerant retry prompt instead of repeating old slot
                    assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
                    retry_reply = self.engine.format_stt_retry_reply(session.triage, assessment)
                    tts = await self._async_synthesize_for_session(session, retry_reply.text_spoken, assessment)
                    retry_event = AgentEvent(
                        event_type="system.stt_retry",
                        call_id=call_id,
                        payload={"reason": "Sarvam STT request failed or timed out"},
                    )
                    self._emit(session, [retry_event])
                    session.mark_bot_speaking(tts.pcm_bytes, sample_rate=tts.sample_rate, client_playback=True)
                    yield {
                        "kind": "agent_chunk",
                        "call_id": call_id,
                        "chunk_index": 0,
                        "text_spoken": retry_reply.text_spoken,
                        "assessment": assessment,
                        "tts": tts,
                        "language": session.triage.language,
                    }
                    outcome = self._finalize_caller_turn(
                        session,
                        retry_reply,
                        assessment,
                        tts,
                        [],
                        [],
                        False,
                        caller_transcript="",
                    )
                    yield {"kind": "agent_done", "call_id": call_id, "outcome": outcome}
                    return

            assessment, events, outbound_frames, barge_in = self._pre_assess_turn(
                session, pcm_bytes, effective_text, trailing_silence_s
            )
            # Publish caller transcript & emotion events immediately before LLM/TTS completes
            if events:
                self._emit(session, events)
                events = []

            yield {
                "kind": "caller_heard",
                "call_id": call_id,
                "caller_transcript": effective_text,
                "assessment": assessment,
                "barge_in_triggered": barge_in,
            }

            all_tts_pcm = bytearray()
            last_tts: TTSOutput | None = None
            final_reply: AgentReply | None = None
            chunk_index = 0

            async for item_kind, payload_obj, _provider, _tcs in self.engine.async_stream_caller_turn_clauses(
                session.triage, effective_text, assessment
            ):
                if item_kind == "clause":
                    clause_text = str(payload_obj)
                    tts = await self._async_synthesize_for_session(session, clause_text, assessment)
                    last_tts = tts
                    all_tts_pcm.extend(tts.pcm_bytes)
                    session.mark_bot_speaking(bytes(all_tts_pcm), sample_rate=tts.sample_rate, client_playback=True)
                    yield {
                        "kind": "agent_chunk",
                        "call_id": call_id,
                        "chunk_index": chunk_index,
                        "text_spoken": clause_text,
                        "assessment": assessment,
                        "tts": tts,
                        "language": session.triage.language,
                    }
                    chunk_index += 1
                elif item_kind == "done":
                    final_reply = payload_obj

            if final_reply is not None:
                combined_tts = TTSOutput(
                    pcm_bytes=bytes(all_tts_pcm),
                    sample_rate=last_tts.sample_rate if last_tts else session.sample_rate,
                    provider=last_tts.provider if last_tts else "sarvam_bulbul",
                    pace=assessment.adaptation.pace,
                    tone=assessment.adaptation.tone,
                )
                outcome = self._finalize_caller_turn(
                    session,
                    final_reply,
                    assessment,
                    combined_tts,
                    events,
                    outbound_frames,
                    barge_in,
                    caller_transcript=effective_text,
                )
                yield {
                    "kind": "agent_done",
                    "call_id": call_id,
                    "outcome": outcome,
                }
        finally:
            session.processing_turn = False
            session.caller_currently_speaking = False
            session.last_caller_activity_monotonic = time.monotonic()

    def process_silence_tick(self, call_id: str, silence_seconds: float = 4.0) -> TurnOutcome:
        """Handle >3.5s caller silence (SHOCK_SILENT) synchronously with a gentle check-in."""
        return self.process_caller_turn(
            call_id=call_id,
            transcript_text="",
            pcm_bytes=b"",
            trailing_silence_s=silence_seconds,
        )

    async def async_process_silence_tick(
        self,
        call_id: str,
        silence_seconds: float = 4.0,
        publish_outcome: bool = True,
    ) -> TurnOutcome:
        """Handle >3.5s caller silence (SHOCK_SILENT) asynchronously with a gentle check-in."""
        session = self.sessions[call_id]
        session.shock_checked_in = True
        session.shock_checkin_count += 1
        session.last_shock_checkin_monotonic = time.monotonic()
        outcome = await self.async_process_caller_turn(
            call_id=call_id,
            transcript_text="",
            pcm_bytes=b"",
            trailing_silence_s=silence_seconds,
        )
        if publish_outcome:
            self._publish_outcome(call_id, outcome)
        return outcome

    def _prepare_location_update(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        source: str = "gps",
        landmark_note: str = "",
        allocate_locally: bool = True,
    ) -> tuple[CallSession, AgentReply, EmotionAssessment]:
        call_id = self.tools.token_to_call_id.get(token_or_call_id, token_or_call_id)
        if call_id not in self.sessions:
            raise KeyError(f"Unknown location token or call_id: {token_or_call_id}")

        session = self.sessions[call_id]
        if landmark_note and not session.triage.spoken_landmark:
            session.triage.spoken_landmark = landmark_note
        effective_addr = address_text or landmark_note or f"{lat:.4f}, {lng:.4f}"

        reply = self.engine.handle_location_received(
            record=session.triage,
            lat=lat,
            lng=lng,
            accuracy_m=accuracy_m,
            address_text=effective_addr,
            allocate_locally=allocate_locally,
        )
        if source == "manual":
            session.triage.location_status = "MANUAL"
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        return session, reply, assessment

    def _finalize_location_update(
        self,
        session: CallSession,
        reply: AgentReply,
        assessment: EmotionAssessment,
        tts: TTSOutput,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
    ) -> TurnOutcome:
        outbound = build_exotel_media_frames(session.stream_sid, tts.pcm_bytes)
        session.mark_bot_speaking(tts.pcm_bytes)
        session.transcript.append(
            TranscriptEntry(
                speaker="SYSTEM",
                language="en-IN",
                text_original=f"GPS locked ({lat:.5f}, {lng:.5f}) +/-{accuracy_m:.0f}m - {address_text}",
                text_english=f"GPS locked ({lat:.5f}, {lng:.5f}) +/-{accuracy_m:.0f}m - {address_text}",
                emotion_label=session.triage.emotion_state.value,
                confidence=1.0,
            )
        )
        session.transcript.append(
            TranscriptEntry(
                speaker="AGENT",
                language=reply.language,
                text_original=reply.text_spoken,
                text_english=reply.text_english,
                emotion_label=reply.emotion_state.value,
                confidence=1.0,
            )
        )

        amb = session.triage.assigned_ambulance
        events = [
            AgentEvent(
                event_type="incident.location_locked",
                call_id=session.call_id,
                payload={
                    "lat": lat,
                    "lng": lng,
                    "accuracy_m": accuracy_m,
                    "address_text": address_text,
                    "location_status": session.triage.location_status,
                },
            ),
        ]
        if amb is not None:
            events.append(
                AgentEvent(
                    event_type="ambulance.assigned",
                    call_id=session.call_id,
                    payload={
                        "ambulance_id": amb.ambulance_id,
                        "vehicle_number": amb.vehicle_number,
                        "ambulance_type": amb.ambulance_type,
                        "driver_name": amb.driver_name,
                        "driver_phone": amb.driver_phone,
                        "eta_minutes": amb.eta_minutes,
                        "distance_km": amb.distance_km,
                    },
                )
            )
        events.append(
            AgentEvent(
                event_type="transcript.delta",
                call_id=session.call_id,
                payload={
                    "speaker": "AGENT",
                    "language": reply.language,
                    "text_original": reply.text_spoken,
                    "text_english": reply.text_english,
                    "emotion_state": reply.emotion_state.value,
                    "tts_provider": tts.provider,
                },
            )
        )
        self._emit(session, events)
        return TurnOutcome(
            reply=reply,
            assessment=assessment,
            tts=tts,
            outbound_exotel_frames=outbound,
            events=events,
        )

    def handle_location_webhook(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float = 8.0,
        address_text: str = "Near Anna Nagar Arch, Chennai",
        source: str = "gps",
        landmark_note: str = "",
    ) -> TurnOutcome:
        """Handle mid-call GPS submission synchronously."""
        session, reply, assessment = self._prepare_location_update(
            token_or_call_id, lat, lng, accuracy_m, address_text, source, landmark_note
        )
        tts = self._synthesize_for_session(session, reply.text_spoken, assessment)
        return self._finalize_location_update(
            session, reply, assessment, tts, lat, lng, accuracy_m, session.triage.address_text or address_text
        )

    async def async_handle_location_webhook(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float = 8.0,
        address_text: str = "GPS Pin Location",
        source: str = "gps",
        landmark_note: str = "",
    ) -> TurnOutcome:
        """Handle mid-call GPS submission asynchronously and notify live listeners."""
        call_id = self.tools.token_to_call_id.get(token_or_call_id, token_or_call_id)
        existing_sess = self.sessions.get(call_id)
        already_locked = (
            existing_sess is not None
            and existing_sess.triage.assigned_ambulance is not None
            and existing_sess.triage.location_status in {"RECEIVED", "MANUAL"}
            and existing_sess.triage.latitude is not None
            and existing_sess.triage.longitude is not None
            and abs(existing_sess.triage.latitude - lat) < 0.0005
            and abs(existing_sess.triage.longitude - lng) < 0.0005
            and (not address_text or address_text == "GPS Pin Location" or address_text == existing_sess.triage.address_text)
        )
        use_remote_dispatch = self.dispatch_client.enabled
        session, reply, assessment = self._prepare_location_update(
            token_or_call_id,
            lat,
            lng,
            accuracy_m,
            address_text,
            source,
            landmark_note,
            allocate_locally=not use_remote_dispatch,
        )
        if already_locked:
            return TurnOutcome(reply=reply, assessment=assessment, tts=None)

        if use_remote_dispatch:
            init_task = self._dispatch_init_tasks.get(session.call_id)
            if init_task is not None and not init_task.done():
                try:
                    await init_task
                except Exception:
                    pass
            effective_addr = session.triage.address_text or address_text
            remote_res = await self.dispatch_client.submit_location(
                token_or_call_id=session.triage.location_token or session.call_id,
                lat=lat,
                lng=lng,
                accuracy_m=accuracy_m,
                address_text=effective_addr,
                source=source,
                landmark_note=landmark_note,
            )
            if remote_res is None:
                # Fallback to local fleet allocator if dispatch-api is unreachable
                reply = self.engine.handle_location_received(
                    record=session.triage,
                    lat=lat,
                    lng=lng,
                    accuracy_m=accuracy_m,
                    address_text=effective_addr,
                    allocate_locally=True,
                )

        tts = await self._async_synthesize_for_session(session, reply.text_spoken, assessment)
        outcome = self._finalize_location_update(
            session, reply, assessment, tts, lat, lng, accuracy_m, session.triage.address_text or address_text
        )
        self._publish_outcome(session.call_id, outcome)
        return outcome

    async def async_notify_dispatch_assigned(
        self,
        call_id: str,
        payload: dict[str, Any],
    ) -> TurnOutcome:
        """Handle callback from dispatch-api when an ambulance accepts (or is manually assigned)."""
        session = self.sessions.get(call_id)
        if session is None:
            raise KeyError(f"Unknown call_id: {call_id}")

        dist_km = round(float(payload.get("distance_meters") or 0.0) / 1000.0, 2)
        eta_minutes = int(payload.get("eta_minutes") or max(1, round(float(payload.get("eta_seconds") or 300) / 60)))
        allocation = AmbulanceAllocation(
            ambulance_id=str(payload.get("ambulance_id") or ""),
            vehicle_number=str(payload.get("vehicle_number") or ""),
            ambulance_type=str(payload.get("ambulance_type") or "ALS"),
            driver_name=str(payload.get("driver_name") or ""),
            driver_phone=str(payload.get("driver_phone") or ""),
            distance_km=dist_km,
            eta_minutes=eta_minutes,
            status="DISPATCHED",
        )
        session.triage.assigned_ambulance = allocation
        session.triage.status = "AMBULANCE_EN_ROUTE"

        reply = self.engine.format_dispatch_assigned_reply(session.triage, allocation)
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        tts = await self._async_synthesize_for_session(session, reply.text_spoken, assessment)
        outbound = build_exotel_media_frames(session.stream_sid, tts.pcm_bytes)
        session.mark_bot_speaking(tts.pcm_bytes)

        session.transcript.append(
            TranscriptEntry(
                speaker="AGENT",
                language=reply.language,
                text_original=reply.text_spoken,
                text_english=reply.text_english,
                emotion_label=reply.emotion_state.value,
                confidence=1.0,
            )
        )
        events = [
            AgentEvent(
                event_type="ambulance.assigned",
                call_id=session.call_id,
                payload={
                    "ambulance_id": allocation.ambulance_id,
                    "vehicle_number": allocation.vehicle_number,
                    "ambulance_type": allocation.ambulance_type,
                    "driver_name": allocation.driver_name,
                    "driver_phone": allocation.driver_phone,
                    "eta_minutes": allocation.eta_minutes,
                    "distance_km": allocation.distance_km,
                },
            ),
            AgentEvent(
                event_type="transcript.delta",
                call_id=session.call_id,
                payload={
                    "speaker": "AGENT",
                    "language": reply.language,
                    "text_original": reply.text_spoken,
                    "text_english": reply.text_english,
                    "emotion_state": reply.emotion_state.value,
                    "tts_provider": tts.provider,
                },
            ),
        ]
        self._emit(session, events)
        outcome = TurnOutcome(
            reply=reply,
            assessment=assessment,
            tts=tts,
            outbound_exotel_frames=outbound,
            events=events,
        )
        self._publish_outcome(session.call_id, outcome)
        return outcome

    def get_session_by_token(self, token: str) -> CallSession | None:
        call_id = self.tools.token_to_call_id.get(token)
        if not call_id:
            return None
        return self.sessions.get(call_id)

    def end_call(self, call_id: str) -> None:
        session = self.sessions.get(call_id)
        if session is None:
            return
        if session.triage.status == "CALL_ACTIVE":
            session.triage.status = "CALL_ENDED"
        session.ended = True
        session.mark_bot_playback_done()
        self._emit(
            session,
            [
                AgentEvent(
                    event_type="call.ended",
                    call_id=call_id,
                    payload={"status": session.triage.status},
                )
            ],
        )

    def process_exotel_ws_message(
        self,
        raw_message: str,
        active_call_id: str | None = None,
    ) -> tuple[str | None, list[str]]:
        """Process a raw Exotel WebSocket JSON frame synchronously."""
        ev = parse_exotel_message(raw_message)

        if ev.event == "connected":
            return active_call_id, []

        if ev.event == "start":
            session, outcome = self.start_call(
                call_id=ev.call_sid,
                caller_phone=ev.caller_phone,
                stream_sid=ev.stream_sid,
                sample_rate=ev.sample_rate,
            )
            return session.call_id, outcome.outbound_exotel_frames

        if ev.event == "media":
            cid = active_call_id or ev.stream_sid
            if cid not in self.sessions:
                return active_call_id, []
            session = self.sessions[cid]
            outbound: list[str] = []

            if session.bot_speaking and session.vad.is_speech(ev.payload_bytes):
                session.bot_speaking = False
                outbound.append(build_exotel_clear_frame(session.stream_sid))

            session.audio_buffer.extend(ev.payload_bytes)
            window_bytes = int(session.sample_rate * self.settings.emotion_window_seconds * 2)
            if len(session.audio_buffer) >= window_bytes:
                chunk = bytes(session.audio_buffer[:window_bytes])
                del session.audio_buffer[:window_bytes]
                outcome = self.process_caller_turn(cid, transcript_text="", pcm_bytes=chunk)
                outbound.extend(outcome.outbound_exotel_frames)
            return cid, outbound

        if ev.event == "stop":
            cid = active_call_id or ev.stream_sid
            if cid and cid in self.sessions:
                self.end_call(cid)
            return cid, []

        return active_call_id, []

    async def async_process_exotel_ws_message(
        self,
        raw_message: str,
        active_call_id: str | None = None,
    ) -> tuple[str | None, list[str]]:
        """Process a raw Exotel WebSocket JSON frame asynchronously without blocking the event loop."""
        ev = parse_exotel_message(raw_message)

        if ev.event == "connected":
            return active_call_id, []

        if ev.event == "start":
            session, outcome = await self.async_start_call(
                call_id=ev.call_sid,
                caller_phone=ev.caller_phone,
                stream_sid=ev.stream_sid,
                sample_rate=ev.sample_rate,
            )
            return session.call_id, outcome.outbound_exotel_frames

        if ev.event == "media":
            cid = active_call_id or ev.stream_sid
            if cid not in self.sessions:
                return active_call_id, []
            session = self.sessions[cid]
            outbound: list[str] = []

            if session.vad.is_speech(ev.payload_bytes):
                session.audio_buffer_has_voice = True
                session.last_caller_activity_monotonic = time.monotonic()
                session.shock_checked_in = False
                if session.is_bot_speaking_now():
                    session.mark_bot_playback_done()
                    outbound.append(build_exotel_clear_frame(session.stream_sid))

            session.audio_buffer.extend(ev.payload_bytes)
            window_bytes = int(session.sample_rate * self.settings.emotion_window_seconds * 2)
            if len(session.audio_buffer) >= window_bytes:
                chunk = bytes(session.audio_buffer[:window_bytes])
                del session.audio_buffer[:window_bytes]
                had_voice = session.audio_buffer_has_voice or session.vad.is_speech(chunk)
                session.audio_buffer_has_voice = False
                session.vad.reset()
                if had_voice:
                    outcome = await self.async_process_caller_turn(cid, transcript_text="", pcm_bytes=chunk)
                    outbound.extend(outcome.outbound_exotel_frames)
            return cid, outbound

        if ev.event == "stop":
            cid = active_call_id or ev.stream_sid
            if cid and cid in self.sessions:
                self.end_call(cid)
            return cid, []

        return active_call_id, []

    def _synthesize_for_session(
        self,
        session: CallSession,
        text: str,
        assessment: EmotionAssessment,
    ) -> TTSOutput:
        """Route TTS synchronously to Phase 1 (Sarvam Bulbul) or Phase 2 (AWS Polly)."""
        lang = session.triage.language
        if lang.startswith("ta") or not self.settings.aws_configured or self.polly._access_denied:
            return self.sarvam.synthesize_pcm(
                text=text,
                adaptation=assessment.adaptation,
                language_code=lang,
                sample_rate=session.sample_rate,
            )

        pcm = self.polly.synthesize_ssml_pcm(
            text,
            assessment.adaptation,
            language_code=lang,
            sample_rate=session.sample_rate,
        )
        if pcm:
            return TTSOutput(
                pcm_bytes=pcm,
                sample_rate=session.sample_rate,
                provider="aws_polly_ssml",
                pace=assessment.adaptation.pace,
                tone=assessment.adaptation.tone,
            )
        return self.sarvam.synthesize_pcm(
            text=text,
            adaptation=assessment.adaptation,
            language_code=lang,
            sample_rate=session.sample_rate,
        )

    async def _async_synthesize_for_session(
        self,
        session: CallSession,
        text: str,
        assessment: EmotionAssessment,
    ) -> TTSOutput:
        """Route TTS asynchronously to Phase 1 (Sarvam Bulbul) or Phase 2 (AWS Polly)."""
        lang = session.triage.language
        if lang.startswith("ta") or not self.settings.aws_configured or self.polly._access_denied:
            return await self.sarvam.async_synthesize_pcm(
                text=text,
                adaptation=assessment.adaptation,
                language_code=lang,
                sample_rate=session.sample_rate,
            )

        pcm = await self.polly.async_synthesize_ssml_pcm(
            text,
            assessment.adaptation,
            language_code=lang,
            sample_rate=session.sample_rate,
        )
        if pcm:
            return TTSOutput(
                pcm_bytes=pcm,
                sample_rate=session.sample_rate,
                provider="aws_polly_ssml",
                pace=assessment.adaptation.pace,
                tone=assessment.adaptation.tone,
            )
        return await self.sarvam.async_synthesize_pcm(
            text=text,
            adaptation=assessment.adaptation,
            language_code=lang,
            sample_rate=session.sample_rate,
        )
