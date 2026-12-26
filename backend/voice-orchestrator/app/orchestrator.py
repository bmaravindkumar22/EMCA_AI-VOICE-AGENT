"""Main Emotion-Assisted Emergency Call Orchestrator (Section 4, 5, 6, 7)."""

from __future__ import annotations

import asyncio
import re
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from typing import Any

import httpx

from app.triage.language import SUPPORTED, WORDS_TO_SWITCH, requested_language
from app.adapters.audio_utils import SimpleVAD
from app.adapters.aws_transcribe_polly import AWSTranscribePollyAdapter
from app.adapters.dispatch_client import DispatchApiClient
from app.adapters.exotel_ws import (
    build_exotel_clear_frame,
    build_exotel_media_frames,
    parse_exotel_message,
)
from app.adapters.sarvam_stt_tts import SarvamSpeechAdapter, TTSOutput
from app.config import Settings
from app.errors import ProviderError
from app.emotion.distress_detector import DistressDetector
from app.models import (
    TriageSeverity,
    AgentEvent,
    AmbulanceAllocation,
    EmotionAssessment,
    TranscriptEntry,
    TriageRecord,
)
from app.triage.engine import AgentReply, TriageConversationEngine
from app.triage.tools import TriageToolRegistry

logger = logging.getLogger("emca")

# Exotel phone audio is cut into turns at the caller's pauses.
# People in distress pause mid-sentence; answering sooner than this talks over them.
# Quiet that ends the caller's turn. HIGH answers soonest, LOW waits longest for people who pause a lot.
TURN_SILENCE_S = {"HIGH": 0.8, "MEDIUM": 1.2, "LOW": 1.8}
# Less speech than this is a click or a breath, not an answer.
MIN_SPEECH_S = 0.25
# Sounds that carry no answer; replying to them talks over the person who is still thinking.
_FILLERS = {"ஆ", "ம்", "ம்ம்", "ஆங்", "ஹ்ம்", "hmm", "uh", "um", "हम्म"}
# This much new speech while a reply is being prepared means the caller has not finished.
STILL_TALKING_S = 0.4
# Seconds after sending at which the location SMS is checked for a late rejection.
SMS_CHECK_DELAYS = (3.0, 8.0)
MAX_UTTERANCE_S = 15.0
PRE_ROLL_S = 0.3
# A cough, click or line echo must not cut the agent off mid-sentence.
BARGE_IN_SPEECH_S = 0.5
CLOSE_AFTER_QUIET_S = 3.0  # silence after the goodbye before hanging up
CLOSE_AT_LATEST_S = 45.0
PLACE_TRIES = 6  # caller turns without a usable place before a person takes over
# Without these the caller cannot be helped by the agent, so a person has to take over.
HANDOFF_SERVICES = {"sarvam_stt", "sarvam_tts", "sarvam_llm", "aws_bedrock", "aws_polly", "voice_agent"}


def _split_first_sentence(text: str) -> tuple[str, str]:
    """("first sentence", "the rest"), or (text, "") when there is nothing worth splitting."""
    match = re.match(r"(.{6,}?[.?!।])\s+(.{8,})$", text.strip(), re.S)
    return (match.group(1), match.group(2)) if match else (text, "")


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
    voiced_bytes: int = 0
    interrupt_bytes: int = 0
    interruptions: int = 0
    tried_landmark: str = ""
    mass_alerted: bool = False
    language_chosen: bool = False  # the caller asked for it, so stop guessing
    turns_without_place: int = 0
    to_desk: bool = False
    pending_audio: bytearray = field(default_factory=bytearray)
    phone_turn_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    silence_bytes: int = 0
    clear_voiced_bytes: int = 0  # speech heard while the agent was quiet, or loud enough to stop it
    turn_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    is_phone: bool = False
    handoff: asyncio.Event = field(default_factory=asyncio.Event)
    hangup: asyncio.Event = field(default_factory=asyncio.Event)  # set once the call is wound up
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
        now = time.monotonic()
        # Audio sent while earlier audio is still playing is queued behind it.
        start = max(now, self.bot_speaking_until_monotonic) if self.bot_speaking else now
        self.bot_speaking = True
        self.bot_speaking_until_monotonic = start + max(0.3, duration_s)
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
    """Coordinates phone/browser audio, emotion detection, the live LLM, SMS and dispatch-api."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.sms_check_delays = SMS_CHECK_DELAYS
        self.settings = settings or Settings.from_env()
        self.tools = TriageToolRegistry(self.settings)
        self.sarvam = SarvamSpeechAdapter(self.settings)
        self.engine = TriageConversationEngine(self.settings, self.tools, sarvam_adapter=self.sarvam)
        self.polly = AWSTranscribePollyAdapter(self.settings)
        self.dispatch_client = DispatchApiClient(self.settings)
        self.sessions: dict[str, CallSession] = {}
        self.event_bus = EventBus()
        self._outcome_listeners: dict[str, tuple[str, asyncio.Queue[TurnOutcome]]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._dispatch_init_tasks: dict[str, asyncio.Task[Any]] = {}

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
                queue.get_nowait()
            queue.put_nowait(outcome)

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        await self.sarvam.aclose()
        await self.dispatch_client.aclose()

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Background task failed", exc_info=task.exception())

    def _emit(self, session: CallSession, events: list[AgentEvent]) -> None:
        for ev in events:
            session.events.append(ev)
            self.event_bus.publish(ev)

    def report_error(self, session: CallSession, exc: Exception | str, handoff: bool = False) -> None:
        """Log a failure and show it on the live screens. No substitute result is produced."""
        message = str(exc)
        logger.error("Call %s: %s", session.call_id, message)
        service = exc.service if isinstance(exc, ProviderError) else "voice_agent"
        self._emit(
            session,
            [AgentEvent(event_type="system.error", call_id=session.call_id,
                        payload={"service": service, "detail": message})],
        )
        release = session.is_phone and (handoff or service in HANDOFF_SERVICES) and not session.handoff.is_set()
        if release:
            session.handoff.set()  # the Exotel socket closes and the call flow rings the desk
            self._spawn(self._alert(f"Call from {session.caller_phone} released to the desk: {service} failed"))
        elif session.handoff.is_set() or service == "dispatch_api":
            return
        if service == "exotel_sms":
            if session.triage.sms_failures > 1:
                return  # already on the dashboard
            note = "The location SMS could not be sent. Call the caller to get the location."
            self._spawn(self._alert(f"Location SMS failed for {session.caller_phone}. Call them for the location."))
        else:
            note = f"The AI agent failed ({service.replace('_', ' ')}). " + (
                "The call was released to the desk. Check that it was answered." if release else "Call the caller back."
            )
        entry = TranscriptEntry(
            speaker="SYSTEM", language="en-IN", text_original=note,
            text_english="", emotion_label=session.triage.emotion_state.value, confidence=1.0,
        )
        self._sync_dispatch(session, lambda: self.dispatch_client.append_transcript(session.call_id, entry))

    async def _alert(self, text: str) -> None:
        url = self.settings.alert_webhook_url
        if not url:
            return
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                (await client.post(url, json={"text": text})).raise_for_status()
        except httpx.HTTPError as exc:
            logger.error("Alert could not be sent: %s", type(exc).__name__)

    def _sync_dispatch(self, session: CallSession, fn: Any) -> None:
        """Run dispatch-api writes in the background, after the incident has been created."""

        async def _run() -> None:
            init_task = self._dispatch_init_tasks.get(session.call_id)
            if init_task is not None:
                await asyncio.wait({init_task})
            try:
                await fn()
            except ProviderError as exc:
                self.report_error(session, exc)

        self._spawn(_run())

    async def _transcribe(self, session: CallSession, pcm_bytes: bytes) -> str:
        """Speech to text. Until the caller chooses, their language is detected from what they say."""

        async def stt(language: str) -> Any:
            return await self.sarvam.async_transcribe_pcm(
                pcm_bytes, sample_rate=session.sample_rate, language_code=language
            )

        current = session.triage.language
        if session.language_chosen or (session.triage.lock_language and not session.is_phone):
            return (await stt(current)).transcript
        heard = await stt("unknown")
        if heard.language_code == current:
            return heard.transcript
        said = heard.transcript
        if heard.language_code in SUPPORTED and (
            len(said.split()) >= WORDS_TO_SWITCH or requested_language(said)
        ):
            session.triage.language = heard.language_code
            return said
        return (await stt(current)).transcript  # too little to go on: stay in the current language

    async def _speak(self, session: CallSession, text: str, assessment: EmotionAssessment) -> TTSOutput | None:
        """Sarvam Bulbul speaks every supported language."""
        try:
            return await self.sarvam.async_synthesize_pcm(
                text=text, adaptation=assessment.adaptation,
                language_code=session.triage.language, sample_rate=session.sample_rate,
            )
        except ProviderError as exc:
            self.report_error(session, exc)
            return None

    async def _speak_reply(
        self, session: CallSession, text: str, assessment: EmotionAssessment
    ) -> tuple[TTSOutput | None, list[str]]:
        """Voice a reply. On a phone call the first sentence is sent while the rest is still being made.

        Returns the audio still to be sent.
        """
        first, rest = _split_first_sentence(text)
        listening = any(call == session.call_id for call, _ in self._outcome_listeners.values())
        still_talking = session.voiced_bytes >= STILL_TALKING_S * session.sample_rate * 2
        if not (rest and session.is_phone and listening) or still_talking:
            tts = await self._speak(session, text, assessment)
            if tts is None:
                return None, []
            session.mark_bot_speaking(tts.pcm_bytes, sample_rate=tts.sample_rate)
            return tts, build_exotel_media_frames(session.stream_sid, tts.pcm_bytes)

        later = asyncio.create_task(self._speak(session, rest, assessment))
        head = await self._speak(session, first, assessment)
        if head is None:
            later.cancel()
            return None, []
        interruptions = session.interruptions
        session.mark_bot_speaking(head.pcm_bytes, sample_rate=head.sample_rate)
        self._publish_outcome(session.call_id, TurnOutcome(
            outbound_exotel_frames=build_exotel_media_frames(session.stream_sid, head.pcm_bytes)
        ))
        tail = await later
        if tail is None or session.interruptions != interruptions:
            return head, []  # they spoke over the first sentence: do not carry on with the second
        session.mark_bot_speaking(tail.pcm_bytes, sample_rate=tail.sample_rate)
        return tail, build_exotel_media_frames(session.stream_sid, tail.pcm_bytes)

    async def _deliver(
        self,
        session: CallSession,
        reply: AgentReply,
        assessment: EmotionAssessment,
        events: list[AgentEvent],
        caller_transcript: str = "",
        barge_in: bool = False,
    ) -> TurnOutcome:
        """Synthesize a reply, record it, and emit its events."""
        if session.triage.triage_severity == TriageSeverity.CRITICAL:
            assessment = replace(
                assessment, adaptation=replace(assessment.adaptation, pace=1.12, polly_rate_ssml="110%")
            )
        tts, frames = await self._speak_reply(session, reply.text_spoken, assessment)

        session.transcript.append(
            TranscriptEntry(
                speaker="AGENT", language=reply.language, text_original=reply.text_spoken,
                text_english=reply.text_english, emotion_label=reply.emotion_state.value,
                confidence=assessment.confidence,
            )
        )
        events.append(
            AgentEvent(
                event_type="transcript.delta",
                call_id=session.call_id,
                payload={
                    "speaker": "AGENT", "language": reply.language,
                    "text_original": reply.text_spoken, "text_english": reply.text_english,
                    "emotion_state": reply.emotion_state.value,
                    "llm_provider": reply.llm_provider,
                    "tts_provider": tts.provider if tts else "",
                },
            )
        )
        logger.info("Call %s: agent [%s] %s | %s", session.call_id[:8], reply.language, reply.text_spoken,
                    reply.text_english)
        self._emit(session, events)
        return TurnOutcome(
            reply=reply, assessment=assessment, tts=tts, outbound_exotel_frames=frames,
            barge_in_triggered=barge_in, events=events, caller_transcript=caller_transcript,
        )

    async def async_start_call(
        self,
        call_id: str | None = None,
        caller_phone: str = "",
        stream_sid: str | None = None,
        sample_rate: int | None = None,
        language: str | None = None,
        lock_language: bool = False,
        is_phone: bool = False,
    ) -> tuple[CallSession, TurnOutcome]:
        """Answer a call and speak the greeting."""
        if not caller_phone:
            raise ValueError("caller_phone is required")
        t0 = time.perf_counter()
        cid = call_id or f"call-{uuid.uuid4().hex[:8]}"
        sr = sample_rate or self.settings.sample_rate
        record = TriageRecord(
            incident_id=str(uuid.uuid4()),
            exotel_call_sid=cid,
            caller_phone=caller_phone,
            language=language or self.settings.default_language,
            lock_language=lock_language or is_phone,
        )
        self.tools.register_record(record)
        logger.info("Call %s: started (%s)", cid[:8], "phone" if is_phone else "test console")
        session = CallSession(
            call_id=cid,
            stream_sid=stream_sid or f"stream-{uuid.uuid4().hex[:8]}",
            caller_phone=caller_phone,
            sample_rate=sr,
            triage=record,
            detector=DistressDetector(
                sample_rate=sr, shock_silence_threshold_s=self.settings.shock_silence_threshold_seconds
            ),
            vad=SimpleVAD(),
            is_phone=is_phone,
        )
        self.sessions[cid] = session
        session.triage.sms_disabled = not self.settings.location_sms_enabled
        self._dispatch_init_tasks[cid] = self._spawn(self._create_incident(session))

        greeting = self.engine.initial_greeting(record)
        assessment = session.detector.assess(pcm_bytes=b"", transcript_text="")
        created = AgentEvent(
            event_type="incident.created",
            call_id=cid,
            payload={
                "incident_id": record.incident_id, "caller_phone": caller_phone,
                "language": record.language, "greeting": greeting.text_spoken,
            },
        )
        outcome = await self._deliver(session, greeting, assessment, [created])
        session.answer_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return session, outcome

    async def _create_incident(self, session: CallSession) -> None:
        try:
            await self.dispatch_client.create_incident(session.triage)
        except ProviderError as exc:
            self.report_error(session, exc, handoff=True)  # nothing can be dispatched without a case

    def _assess_turn(
        self,
        session: CallSession,
        pcm_bytes: bytes,
        text: str,
        trailing_silence_s: float,
    ) -> tuple[EmotionAssessment, list[AgentEvent]]:
        previous = session.triage.emotion_state
        assessment = session.detector.assess(
            pcm_bytes=pcm_bytes, transcript_text=text,
            trailing_silence_s=trailing_silence_s, sample_rate=session.sample_rate,
        )
        session.triage.emotion_state = assessment.state
        session.triage.emotion_score = assessment.combined_distress_score
        events: list[AgentEvent] = []
        if assessment.state != previous or assessment.reasons:
            events.append(
                AgentEvent(
                    event_type="incident.emotion_updated",
                    call_id=session.call_id,
                    payload={
                        "previous_state": previous.value,
                        "emotion_state": assessment.state.value,
                        "score": assessment.combined_distress_score,
                        "pace": assessment.adaptation.pace,
                        "tone": assessment.adaptation.tone,
                        "acoustic": asdict(assessment.acoustic),
                    },
                )
            )
        if text.strip():
            events.append(
                AgentEvent(
                    event_type="transcript.delta",
                    call_id=session.call_id,
                    payload={
                        "speaker": "CALLER", "language": session.triage.language,
                        "text_original": text, "emotion_state": assessment.state.value,
                    },
                )
            )
        return assessment, events

    async def async_process_caller_turn(
        self,
        call_id: str,
        transcript_text: str = "",
        pcm_bytes: bytes = b"",
        trailing_silence_s: float = 0.0,
    ) -> TurnOutcome:
        """Speech to text, emotion, live LLM, then speech. Failures are reported, never faked."""
        session = self.sessions[call_id]
        async with session.turn_lock:
            session.processing_turn = True
            try:
                return await self._run_turn(session, transcript_text, pcm_bytes, trailing_silence_s)
            finally:
                session.processing_turn = False
                session.caller_currently_speaking = False
                session.last_caller_activity_monotonic = time.monotonic()

    async def _run_turn(
        self,
        session: CallSession,
        text: str,
        pcm_bytes: bytes,
        trailing_silence_s: float,
    ) -> TurnOutcome:
        if not text and pcm_bytes:
            try:
                text = await self._transcribe(session, pcm_bytes)
            except ProviderError as exc:
                self.report_error(session, exc)
                return TurnOutcome()
            if not text or text.strip(" .,?!…").lower() in _FILLERS:
                return TurnOutcome()  # background noise or a filler: keep listening

        asked = requested_language(text)
        if asked:
            session.triage.language = asked
            session.triage.lock_language = session.language_chosen = True

        assessment, events = self._assess_turn(session, pcm_bytes, text, trailing_silence_s)
        self._emit(session, events)

        caller_entry = None
        if text.strip():
            caller_entry = TranscriptEntry(
                speaker="CALLER", language=session.triage.language, text_original=text,
                text_english="", emotion_label=assessment.state.value, confidence=assessment.confidence,
            )
            session.transcript.append(caller_entry)
            logger.info("Call %s: caller [%s] %s", session.call_id[:8], session.triage.language, text)

        try:
            reply, sms_error = await self.engine.async_handle_caller_turn(session.triage, text, assessment)
        except ProviderError as exc:
            self.report_error(session, exc)
            if caller_entry is not None:
                self._sync_dispatch(
                    session, lambda: self.dispatch_client.append_transcript(session.call_id, caller_entry)
                )
            self._sync_dispatch(session, lambda: self.dispatch_client.patch_triage(session.triage))
            return TurnOutcome(assessment=assessment, caller_transcript=text)

        if sms_error:
            # A failed SMS must not be mistaken for the agent failing, which releases the call.
            self.report_error(session, ProviderError("exotel_sms", sms_error.removeprefix("exotel_sms: ")))
        if caller_entry is not None:
            caller_entry.text_english = reply.caller_english

        tool_events = [
            AgentEvent(
                event_type="sms.sent" if tc.startswith("send_location_sms") else "incident.triage_updated",
                call_id=session.call_id,
                payload={
                    "tool_call": tc,
                    "location_url": session.triage.location_url,
                    "location_token": session.triage.location_token,
                    "triage": asdict(session.triage),
                },
            )
            for tc in reply.tool_calls
        ]
        outcome = await self._deliver(session, reply, assessment, tool_events, caller_transcript=text)

        sms_sent = any(tc.startswith("send_location_sms") for tc in reply.tool_calls)
        agent_entry = session.transcript[-1]

        async def _sync_turn() -> None:
            if sms_sent:
                await self.dispatch_client.attach_token(session.call_id, session.triage.location_token)
            if caller_entry is not None:
                await self.dispatch_client.append_transcript(session.call_id, caller_entry)
            await self.dispatch_client.append_transcript(session.call_id, agent_entry)
            await self.dispatch_client.patch_triage(session.triage)

        self._sync_dispatch(session, _sync_turn)
        if sms_sent and self.tools.sms_history:
            self._spawn(self._check_sms_delivery(session, self.tools.sms_history[-1].message_sid))
        self._alert_if_many_hurt(session)
        self._count_place_try(session, heard=bool(text or pcm_bytes))
        if self._can_locate_by_landmark(session):
            session.tried_landmark = self._place_words(session)
            self._spawn(self._locate_by_landmark(session, session.triage.spoken_landmark))
        else:
            self._escalate_if_critical(session)
        return outcome

    def _can_locate_by_landmark(self, session: CallSession) -> bool:
        """Only when the caller cannot get the location link."""
        triage = session.triage
        no_link = triage.sms_disabled or (triage.sms_failures > 0 and not triage.sms_sent)
        return bool(
            no_link and triage.location_status == "PENDING" and (triage.spoken_landmark or triage.area_name)
            and self._place_words(session) != session.tried_landmark
        )

    @staticmethod
    def _place_words(session: CallSession) -> str:
        return f"{session.triage.spoken_landmark}|{session.triage.area_name}"

    def _count_place_try(self, session: CallSession, heard: bool) -> None:
        """Asking the same thing again and again helps nobody: after a few tries a person takes over."""
        triage = session.triage
        if not (heard and session.is_phone and triage.sms_disabled and triage.location_status == "PENDING"):
            return
        session.turns_without_place += 1
        if session.turns_without_place >= PLACE_TRIES and not session.to_desk:
            session.to_desk = True
            self._spawn(self._hand_to_desk(session))

    async def _wait_until_said(self, session: CallSession) -> None:
        while session.is_bot_speaking_now() and not session.ended:
            await asyncio.sleep(0.2)

    async def _hand_to_desk(self, session: CallSession) -> None:
        await self._wait_until_said(session)  # also gives a place search in flight time to answer
        if session.ended or session.triage.location_status != "PENDING":
            session.to_desk = False
            return
        reply = self.engine.format_to_desk_reply(session.triage)
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        outcome = await self._deliver(session, reply, assessment, [])
        self._publish_outcome(session.call_id, outcome)
        self._spawn(self._alert(
            f"Could not get the location on a call. Take it over now. Caller {session.caller_phone}."))
        await self._wait_until_said(session)
        session.handoff.set()  # the Exotel socket closes and the call flow rings the desk

    def _alert_if_many_hurt(self, session: CallSession) -> None:
        """Only one ambulance is assigned automatically, so the desk must send the rest."""
        count = session.triage.patient_count or 0
        if count < 3 or session.mass_alerted:
            return
        session.mass_alerted = True
        note = f"MANY INJURED: about {count} people. Only one ambulance is sent automatically. Send more now."
        entry = TranscriptEntry(
            speaker="SYSTEM", language="en-IN", text_original=note,
            text_english="", emotion_label=session.triage.emotion_state.value, confidence=1.0,
        )
        session.transcript.append(entry)
        self._sync_dispatch(session, lambda: self.dispatch_client.append_transcript(session.call_id, entry))
        self._spawn(self._alert(f"{note} Caller {session.caller_phone}."))

    async def _locate_by_landmark(self, session: CallSession, landmark: str) -> None:
        init_task = self._dispatch_init_tasks.get(session.call_id)
        if init_task is not None:
            await asyncio.wait({init_task})
        triage = session.triage
        try:
            place = await self.dispatch_client.locate_landmark(session.call_id, landmark, triage.area_name)
        except ProviderError as exc:
            self.report_error(session, exc)
            self._escalate_if_critical(session)
            return
        if not place.get("found"):
            triage.landmark_not_found = landmark or triage.area_name
            self._escalate_if_critical(session)
            return
        triage.location_status = "MANUAL"
        triage.latitude, triage.longitude = place["lat"], place["lng"]
        triage.address_text = str(place["name"])
        triage.landmark_not_found = ""
        if triage.assigned_ambulance:
            return  # the driver already accepted and that has been announced
        reply = self.engine.format_place_found_reply(triage, triage.address_text)
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        located = AgentEvent(
            event_type="incident.location_locked", call_id=session.call_id,
            payload={"lat": triage.latitude, "lng": triage.longitude, "address_text": triage.address_text,
                     "location_status": "MANUAL"},
        )
        self._publish_outcome(session.call_id, await self._deliver(session, reply, assessment, [located]))

    async def _check_sms_delivery(self, session: CallSession, message_sid: str) -> None:
        for delay in self.sms_check_delays:
            await asyncio.sleep(delay)
            try:
                reason = await self.tools.sms_client.delivery_failure(message_sid)
            except ProviderError as exc:
                logger.warning("Call %s: %s", session.call_id, exc)
                continue
            if reason:
                # The caller never got a link: stop asking them to tap it, and tell the desk.
                session.triage.sms_sent = False
                session.triage.sms_failures = 1
                self.report_error(session, ProviderError("exotel_sms", f"message not delivered: {reason}"))
                session.triage.sms_failures = 2
                return

    def _escalate_if_critical(self, session: CallSession) -> None:
        """A life-threatening call without a location pin cannot be dispatched automatically: tell the desk."""
        triage = session.triage
        if triage.desk_alerted or triage.triage_severity != TriageSeverity.CRITICAL:
            return
        if triage.location_status != "PENDING" or triage.assigned_ambulance:
            return
        caller_turns = sum(1 for t in session.transcript if t.speaker == "CALLER")
        # Wait briefly for a landmark, so the desk gets something to act on.
        if not triage.spoken_landmark and caller_turns < 3:
            return
        place = triage.spoken_landmark or "not known yet"
        note = f"URGENT: life at risk and no location pin. Landmark: {place}. Call {session.caller_phone} now."
        entry = TranscriptEntry(
            speaker="SYSTEM", language="en-IN", text_original=note,
            text_english="", emotion_label=triage.emotion_state.value, confidence=1.0,
        )

        async def _send() -> None:
            await self.dispatch_client.append_transcript(session.call_id, entry)
            triage.desk_alerted = True  # only once the dashboard really has it

        session.transcript.append(entry)
        self._emit(session, [AgentEvent(event_type="incident.urgent", call_id=session.call_id, payload={"detail": note})])
        self._sync_dispatch(session, _send)
        self._spawn(self._alert(note))

    async def async_process_silence_tick(
        self,
        call_id: str,
        silence_seconds: float = 4.0,
        publish_outcome: bool = True,
    ) -> TurnOutcome:
        """Gentle check-in after the caller has been silent."""
        session = self.sessions[call_id]
        session.shock_checked_in = True
        session.shock_checkin_count += 1
        session.last_shock_checkin_monotonic = time.monotonic()
        outcome = await self.async_process_caller_turn(call_id, trailing_silence_s=silence_seconds)
        if publish_outcome:
            self._publish_outcome(call_id, outcome)
        return outcome

    async def async_handle_location_webhook(
        self,
        token_or_call_id: str,
        lat: float,
        lng: float,
        accuracy_m: float,
        address_text: str,
        source: str = "gps",
        landmark_note: str = "",
    ) -> TurnOutcome:
        """Forward the caller's position to dispatch-api, then tell the caller.

        Raises KeyError for an unknown link and ProviderError if dispatch-api did not accept it.
        """
        call_id = self.tools.token_to_call_id.get(token_or_call_id, token_or_call_id)
        if call_id not in self.sessions:
            raise KeyError(f"Unknown location token or call_id: {token_or_call_id}")
        session = self.sessions[call_id]

        init_task = self._dispatch_init_tasks.get(call_id)
        if init_task is not None:
            await asyncio.wait({init_task})
        try:
            await self.dispatch_client.submit_location(
                token_or_call_id=call_id, lat=lat, lng=lng, accuracy_m=accuracy_m,
                address_text=address_text, source=source, landmark_note=landmark_note,
            )
        except ProviderError as exc:
            self.report_error(session, exc, handoff=True)
            raise

        if landmark_note and not session.triage.spoken_landmark:
            session.triage.spoken_landmark = landmark_note
        reply = self.engine.handle_location_received(session.triage, lat, lng, accuracy_m, address_text)
        if source == "manual":
            session.triage.location_status = "MANUAL"
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        located = AgentEvent(
            event_type="incident.location_locked",
            call_id=call_id,
            payload={
                "lat": lat, "lng": lng, "accuracy_m": accuracy_m, "address_text": address_text,
                "location_status": session.triage.location_status,
            },
        )
        outcome = await self._deliver(session, reply, assessment, [located])
        self._publish_outcome(call_id, outcome)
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
        eta_minutes = int(payload.get("eta_minutes") or max(1, round(float(payload["eta_seconds"]) / 60)))
        allocation = AmbulanceAllocation(
            ambulance_id=str(payload.get("ambulance_id") or ""),
            vehicle_number=str(payload.get("vehicle_number") or ""),
            ambulance_type=str(payload.get("ambulance_type") or ""),
            driver_name=str(payload.get("driver_name") or ""),
            driver_phone=str(payload.get("driver_phone") or ""),
            distance_km=dist_km,
            eta_minutes=eta_minutes,
            status="DISPATCHED",
        )
        session.triage.assigned_ambulance = allocation
        session.triage.status = "AMBULANCE_EN_ROUTE"

        # Someone who is not breathing needs to be coached until the crew arrives, so that call stays open.
        wind_up = session.is_phone and not session.triage.closing and session.triage.breathing_status != "NOT_BREATHING"
        if wind_up:
            session.triage.closing = True
        reply = self.engine.format_dispatch_assigned_reply(session.triage, allocation)
        assessment = session.detector.history[-1] if session.detector.history else session.detector.assess()
        assigned = AgentEvent(event_type="ambulance.assigned", call_id=call_id, payload=asdict(allocation))
        outcome = await self._deliver(session, reply, assessment, [assigned])
        self._publish_outcome(call_id, outcome)
        if wind_up:
            self._spawn(self._wind_up(session))
        return outcome

    async def _wind_up(self, session: CallSession) -> None:
        """Hang up once the goodbye has played and the caller has nothing more to say."""
        started = quiet_since = time.monotonic()
        while not session.ended:
            await asyncio.sleep(0.2)
            now = time.monotonic()
            if session.triage.breathing_status == "NOT_BREATHING":
                session.triage.closing = False  # stay on the line and coach them
                return
            if (session.is_bot_speaking_now() or session.processing_turn
                    or session.caller_currently_speaking or session.pending_audio):
                quiet_since = now
            if now - quiet_since >= CLOSE_AFTER_QUIET_S or now - started >= CLOSE_AT_LATEST_S:
                session.hangup.set()
                return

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
        reason = (
            "passed to the desk" if session.handoff.is_set()
            else "wound up after the ambulance was given" if session.hangup.is_set()
            else "the caller or the phone network hung up"
        )
        logger.info("Call %s: ended, %s", call_id[:8], reason)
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

    def _collect_utterance(self, session: CallSession, pcm: bytes, is_speech: bool) -> bytes:
        """Buffer phone audio until the caller pauses. Returns a finished utterance or b""."""
        bytes_per_s = session.sample_rate * 2
        session.audio_buffer.extend(pcm)
        if is_speech:
            session.voiced_bytes += len(pcm)
            session.silence_bytes = 0
        elif session.voiced_bytes:
            session.silence_bytes += len(pcm)
        else:
            keep = int(PRE_ROLL_S * bytes_per_s)
            del session.audio_buffer[:-keep]
            return b""
        paused = session.silence_bytes >= TURN_SILENCE_S[self.settings.turn_sensitivity] * bytes_per_s
        too_long = len(session.audio_buffer) >= MAX_UTTERANCE_S * bytes_per_s
        if not (paused or too_long):
            return b""
        utterance = bytes(session.audio_buffer)
        session.audio_buffer.clear()
        heard = session.clear_voiced_bytes >= MIN_SPEECH_S * bytes_per_s
        session.voiced_bytes = session.silence_bytes = session.clear_voiced_bytes = 0
        # Noise, or the line echoing the agent's own voice, is not a turn.
        return utterance if heard else b""

    async def _run_phone_turn(self, call_id: str, utterance: bytes) -> None:
        session = self.sessions.get(call_id)
        if session is None:
            return
        session.pending_audio.extend(utterance)
        try:
            async with session.phone_turn_lock:
                # Pieces said while the last turn was running are answered together, once.
                audio = bytes(session.pending_audio)
                session.pending_audio.clear()
                if not audio:
                    return
                outcome = await self.async_process_caller_turn(call_id, pcm_bytes=audio)
                if session.voiced_bytes >= STILL_TALKING_S * session.sample_rate * 2:
                    outcome.outbound_exotel_frames = []  # do not talk over them; the next turn answers
                    session.mark_bot_playback_done()
                self._publish_outcome(call_id, outcome)
        except Exception as exc:
            logger.exception("Call %s: turn crashed", call_id)
            self.report_error(session, exc, handoff=True)

    async def async_process_exotel_ws_message(
        self,
        raw_message: str,
        active_call_id: str | None = None,
    ) -> tuple[str | None, list[str]]:
        """Process one Exotel frame. Caller turns run in the background so barge-in keeps working."""
        ev = parse_exotel_message(raw_message)

        if ev.event == "start":
            session, outcome = await self.async_start_call(
                call_id=ev.call_sid, caller_phone=ev.caller_phone,
                stream_sid=ev.stream_sid, sample_rate=ev.sample_rate, is_phone=True,
            )
            return session.call_id, outcome.outbound_exotel_frames

        session = self.sessions.get(active_call_id or "")
        if session is None:
            return active_call_id, []

        if ev.event == "media":
            outbound: list[str] = []
            is_speech = session.vad.is_speech(ev.payload_bytes)
            if is_speech:
                session.last_caller_activity_monotonic = time.monotonic()
                session.shock_checked_in = False
            if is_speech and session.is_bot_speaking_now():
                session.interrupt_bytes += len(ev.payload_bytes)
                if session.interrupt_bytes >= BARGE_IN_SPEECH_S * session.sample_rate * 2:
                    session.interrupt_bytes = 0
                    session.mark_bot_playback_done()
                    session.interruptions += 1
                    session.clear_voiced_bytes += int(BARGE_IN_SPEECH_S * session.sample_rate * 2)
                    outbound.append(build_exotel_clear_frame(session.stream_sid))
                    self._emit(session, [AgentEvent(
                        event_type="agent.interrupted", call_id=session.call_id,
                        payload={"stopReason": "INTERRUPTED"},
                    )])
            else:
                session.interrupt_bytes = 0
            if is_speech and not session.is_bot_speaking_now():
                session.clear_voiced_bytes += len(ev.payload_bytes)
            utterance = self._collect_utterance(session, ev.payload_bytes, is_speech)
            session.caller_currently_speaking = bool(session.voiced_bytes)
            if session.caller_currently_speaking and is_speech:
                session.caller_speaking_started_monotonic = time.monotonic()
            if utterance:
                self._spawn(self._run_phone_turn(session.call_id, utterance))
            return active_call_id, outbound

        if ev.event == "stop":
            self.end_call(session.call_id)
        return active_call_id, []
