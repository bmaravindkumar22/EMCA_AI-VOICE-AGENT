"""End-to-end tests for VoiceOrchestrator: <1s greeting, SMS mid-call, GPS dispatch, barge-in, shock."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ORCH_DIR = Path(__file__).resolve().parents[1]
if str(_ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(_ORCH_DIR))

from app.adapters.audio_utils import synthesize_test_audio
from app.config import Settings
from app.models import EmotionState, TriageSeverity
from app.orchestrator import VoiceOrchestrator
from app.triage.engine import extract_triage_facts
from app.triage.prompts.emergency_prompt import build_emergency_system_prompt


class TestVoiceOrchestrator(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = Settings(public_base_url="https://sos.yourdomain.in")
        self.orch = VoiceOrchestrator(self.settings)

    def test_instant_greeting_under_one_second_and_high_panic_flow(self) -> None:
        session, start_outcome = self.orch.start_call(
            call_id="call-panic-1",
            caller_phone="+919840099108",
            language="ta-IN",
        )
        self.assertLess(session.answer_latency_ms, 1000.0)
        self.assertIsNotNone(start_outcome.reply)
        self.assertGreater(len(start_outcome.outbound_exotel_frames), 0)

        # Caller screams in Tamil with heavy bleeding & not breathing
        panic_pcm = synthesize_test_audio("panic", 1.8, 8000)
        turn1 = self.orch.process_caller_turn(
            "call-panic-1",
            transcript_text="ஐயோ! ரத்தம் கொட்டுது! மூச்சு விடல!",
            pcm_bytes=panic_pcm,
        )
        self.assertTrue(turn1.barge_in_triggered)
        self.assertEqual(turn1.assessment.state, EmotionState.HIGH_PANIC)
        self.assertTrue(session.triage.sms_sent)
        self.assertIsNotNone(session.triage.location_token)
        self.assertTrue(session.triage.location_url.startswith("https://sos.yourdomain.in/l/"))
        self.assertEqual(session.triage.triage_severity, TriageSeverity.CRITICAL)
        self.assertIn("Trauma Bay 1", session.triage.hospital_prep_requirements)
        self.assertIn("பதற்றப்படாதீங்க", turn1.reply.text_spoken)
        self.assertEqual(turn1.reply.pace, 0.85)

        # Caller taps SMS link -> location_received triggers immediate ambulance allocation
        loc_outcome = self.orch.handle_location_webhook(
            token_or_call_id=session.triage.location_token,
            lat=13.0850,
            lng=80.2101,
            accuracy_m=8.0,
            address_text="Anna Nagar 2nd Ave",
        )
        self.assertIsNotNone(session.triage.assigned_ambulance)
        self.assertEqual(session.triage.location_status, "RECEIVED")
        self.assertIn(session.triage.assigned_ambulance.ambulance_type, {"ALS", "ICU"})
        self.assertIn(session.triage.assigned_ambulance.vehicle_number, loc_outcome.reply.text_spoken)

    def test_shock_silent_prompt_and_system_prompt_rendering(self) -> None:
        session, _ = self.orch.start_call(call_id="call-shock-1", language="ta-IN")
        shock_turn = self.orch.process_silence_tick("call-shock-1", silence_seconds=4.0)
        self.assertEqual(shock_turn.assessment.state, EmotionState.SHOCK_SILENT)
        self.assertIn("நான் இங்க தான் இருக்கேன்", shock_turn.reply.text_spoken)
        self.assertEqual(shock_turn.reply.pause_sensitivity, "low")

        rendered = build_emergency_system_prompt("ta-IN", EmotionState.HIGH_PANIC, session.triage)
        self.assertIn("Current Caller Language: ta-IN", rendered)
        self.assertIn("Current Detected Caller Emotion: HIGH_PANIC", rendered)
        self.assertIn("send_location_sms", rendered)
        self.assertIn("allocate_nearest_ambulance", rendered)
        self.assertIn("upsert_triage_record", rendered)

    def test_landmark_extraction_ignores_substring_at(self) -> None:
        no_landmark = extract_triage_facts("what should i do now for the bleeding?")
        self.assertNotIn("spoken_landmark", no_landmark)

        en_landmark = extract_triage_facts("There is a bike accident near Guindy signal, 2 people injured.")
        self.assertEqual(en_landmark.get("spoken_landmark"), "near Guindy signal")

        ta_landmark = extract_triage_facts("விபத்து பக்கத்துல கோவில் இருக்கு")
        self.assertEqual(ta_landmark.get("spoken_landmark"), "பக்கத்துல கோவில் இருக்கு")

    def test_tanglish_language_stickiness_and_slot_extraction(self) -> None:
        from app.triage.engine import detect_language

        self.assertEqual(detect_language("madhuravoyal", "ta-IN"), "ta-IN")
        self.assertEqual(detect_language("erikarai", "ta-IN"), "ta-IN")
        self.assertEqual(detect_language("mayangitaan", "ta-IN"), "ta-IN")
        self.assertEqual(detect_language("The patient is conscious and bleeding near Guindy", "ta-IN"), "en-IN")

        facts = extract_triage_facts("mayangitaan breething iruku ratham poguthu 1 than thaan")
        self.assertEqual(facts.get("consciousness_status"), "UNCONSCIOUS")
        self.assertEqual(facts.get("breathing_status"), "BREATHING")
        self.assertEqual(facts.get("bleeding_status"), "HEAVY")
        self.assertEqual(facts.get("patient_count"), 1)

    def test_breathing_iruku_does_not_reask_breathing_and_stream_guard_blocks_repeat(self) -> None:
        import asyncio

        session, _ = self.orch.start_call(call_id="call-breath-1", language="ta-IN")
        turn1 = self.orch.process_caller_turn("call-breath-1", transcript_text="breething iruku")
        self.assertEqual(session.triage.breathing_status, "BREATHING")
        self.assertNotIn("மூச்சு விடுறாரா", turn1.reply.text_spoken)
        self.assertNotIn("மூச்சு சீரா", turn1.reply.text_spoken)
        self.assertIn("பேசுறாங்களா", turn1.reply.text_spoken)

        # Even if a live streaming LLM tries to repeat the breathing question, the guard blocks it
        async def _fake_stream(*_args, **_kwargs):
            for chunk in ["அவர் மூச்சு விட ", "முடியுதா? ", "ரத்தத்தை நிறுத்த சுத்தமான துணியை அழுத்தி பிடிங்க."]:
                yield chunk

        orch_live = VoiceOrchestrator(Settings(sarvam_api_key="test-key", enable_live_llm=True))
        orch_live.sarvam.synthesize_pcm = lambda text, adaptation, language_code="ta-IN", sample_rate=8000: orch_live.sarvam._local_tts_stub(text, adaptation, sample_rate)  # type: ignore[method-assign]
        async def _fake_tts(text, adaptation, language_code="ta-IN", sample_rate=8000):
            return orch_live.sarvam._local_tts_stub(text, adaptation, sample_rate)
        orch_live.sarvam.async_synthesize_pcm = _fake_tts  # type: ignore[method-assign]
        sess2, _ = orch_live.start_call(call_id="call-breath-2", language="ta-IN")
        orch_live.sarvam.async_stream_chat_completion = _fake_stream  # type: ignore[method-assign]

        async def _collect():
            parts = []
            async for item in orch_live.async_stream_caller_turn(sess2.call_id, transcript_text="breething iruku"):
                parts.append(item)
            return parts

        events = asyncio.run(_collect())
        done_part = [p for p in events if p["kind"] == "agent_done"][0]
        spoken = done_part["outcome"].reply.text_spoken
        self.assertNotIn("மூச்சு விட முடியுதா", spoken)
        self.assertNotIn("சுத்தமான துணி", spoken)
        self.assertIn("பேசுறாங்களா", spoken)

    def test_caller_speaking_pauses_silence_timer(self) -> None:
        import time

        session, _ = self.orch.start_call(call_id="call-speak-1", language="ta-IN")
        session.mark_bot_playback_done()
        session.last_caller_activity_monotonic = time.monotonic() - 10.0
        self.assertGreaterEqual(session.silence_elapsed_seconds(), 9.0)

        session.caller_currently_speaking = True
        session.caller_speaking_started_monotonic = time.monotonic()
        self.assertEqual(session.silence_elapsed_seconds(), 0.0)

    def test_empty_stt_does_not_repeat_question_and_stt_error_retries_gracefully(self) -> None:
        import asyncio
        from app.adapters.sarvam_stt_tts import STTResult

        orch = VoiceOrchestrator(Settings(sarvam_api_key="test-key", enable_live_llm=False))
        orch.sarvam.synthesize_pcm = lambda text, adaptation, language_code="ta-IN", sample_rate=8000: orch.sarvam._local_tts_stub(text, adaptation, sample_rate)  # type: ignore[method-assign]
        async def _fake_tts(text, adaptation, language_code="ta-IN", sample_rate=8000):
            return orch.sarvam._local_tts_stub(text, adaptation, sample_rate)
        orch.sarvam.async_synthesize_pcm = _fake_tts  # type: ignore[method-assign]

        sess, _ = orch.start_call(call_id="call-stt-1", language="ta-IN")
        noisy_pcm = synthesize_test_audio("calm", duration_s=0.8, sample_rate=8000)

        # Case 1: STT succeeds with empty string (noise) -> no repeated prompt emitted
        async def _empty_ok(*_args, **_kwargs):
            return STTResult(transcript="", language_code="ta-IN", provider="sarvam_saaras:v4")
        orch.sarvam.async_transcribe_pcm = _empty_ok  # type: ignore[method-assign]

        async def _collect():
            return [item async for item in orch.async_stream_caller_turn(sess.call_id, pcm_bytes=noisy_pcm)]

        self.assertEqual(asyncio.run(_collect()), [])

        # Case 2: STT errors/times out -> emits polite retry without repeating old triage slot
        async def _stt_err(*_args, **_kwargs):
            return STTResult(transcript="", language_code="ta-IN", provider="sarvam_error")
        orch.sarvam.async_transcribe_pcm = _stt_err  # type: ignore[method-assign]

        events = asyncio.run(_collect())
        done_part = [p for p in events if p["kind"] == "agent_done"][0]
        self.assertEqual(done_part["outcome"].reply.llm_provider, "stt_retry_fallback")
        self.assertIn("மன்னிக்கவும்", done_part["outcome"].reply.text_spoken)

    def test_meca_heart_attack_and_stroke_six_step_flow(self) -> None:
        session, start_out = self.orch.start_call(call_id="call-meca-1", language="en-IN")
        self.assertEqual(
            start_out.reply.text_spoken,
            "Hello! This is MECA Emergency Medical Assistance Centre. How can I help you?",
        )

        # Turn 1: Caller reports heart attack + chest pain
        t1 = self.orch.process_caller_turn(
            "call-meca-1",
            transcript_text="My father has severe chest pain and a heart attack",
        )
        self.assertEqual(session.triage.triage_severity, TriageSeverity.CRITICAL)
        self.assertTrue(session.triage.sms_sent)
        self.assertEqual(session.triage.patient_count, 1)
        self.assertEqual(t1.reply.text_spoken, "Okay, I understand. Is the patient conscious and responding?")

        # Turn 2: Caller confirms conscious -> Step 3 asks breathing
        t2 = self.orch.process_caller_turn("call-meca-1", transcript_text="Yes, he is")
        self.assertEqual(session.triage.consciousness_status, "CONSCIOUS")
        self.assertEqual(t2.reply.text_spoken, "Is the patient breathing normally?")

        # Turn 3: Caller confirms breathing -> Step 4 instructs SMS link (never asks age, count, or chest pain again)
        t3 = self.orch.process_caller_turn("call-meca-1", transcript_text="Yes")
        self.assertEqual(session.triage.breathing_status, "BREATHING")
        self.assertEqual(
            t3.reply.text_spoken,
            "Alright. We have sent an SMS to your mobile phone. Please open the link and allow location access.",
        )

        # Turn 4: Location received -> Step 5 & 6 reassurance + dispatch
        loc = self.orch.handle_location_webhook(
            token_or_call_id=session.triage.location_token,
            lat=13.0850,
            lng=80.2101,
            accuracy_m=7.0,
            address_text="Anna Nagar, Chennai",
        )
        self.assertIn("Thank you. We have received your location.", loc.reply.text_spoken)
        self.assertIn("Stay calm and remain with the patient.", loc.reply.text_spoken)

    def test_meca_stroke_unconscious_prioritizes_immediate_help(self) -> None:
        session, _ = self.orch.start_call(call_id="call-stroke-1", language="en-IN")
        t1 = self.orch.process_caller_turn(
            "call-stroke-1",
            transcript_text="She had a stroke and is unconscious and not breathing",
        )
        self.assertEqual(session.triage.triage_severity, TriageSeverity.CRITICAL)
        self.assertIn("STROKE", session.triage.suspected_injuries)
        self.assertIn("prioritizing immediate emergency assistance", t1.reply.text_spoken.lower())
        self.assertIn("SMS", t1.reply.text_spoken)

    def test_locked_tamil_stays_tamil_even_with_english_cardiac_words(self) -> None:
        session, start_out = self.orch.start_call(
            call_id="call-ta-lock-1",
            language="ta-IN",
            lock_language=True,
        )
        self.assertIn("வணக்கம்", start_out.reply.text_spoken)

        t1 = self.orch.process_caller_turn("call-ta-lock-1", transcript_text="My father heart attack")
        self.assertEqual(session.triage.language, "ta-IN")
        self.assertEqual(t1.reply.language, "ta-IN")
        self.assertIn("சுயநினைவோடு", t1.reply.text_spoken)

        t2 = self.orch.process_caller_turn("call-ta-lock-1", transcript_text="Yes")
        self.assertEqual(t2.reply.language, "ta-IN")
        self.assertIn("மூச்சு", t2.reply.text_spoken)

        t3 = self.orch.process_caller_turn("call-ta-lock-1", transcript_text="ஆமா")
        self.assertEqual(t3.reply.language, "ta-IN")
        self.assertIn("SMS", t3.reply.text_spoken)

    def test_sarvam_402_falls_back_to_edge_neural_tts_when_available(self) -> None:
        import asyncio
        import httpx
        from app.adapters.sarvam_stt_tts import SarvamSpeechAdapter, TTSOutput
        from app.models import EMOTION_ADAPTATIONS, EmotionState

        adapter = SarvamSpeechAdapter(Settings(sarvam_api_key="test-key"))

        class _ErrClient:
            is_closed = False

            async def post(self, url, **_kwargs):
                req = httpx.Request("POST", url)
                resp = httpx.Response(402, request=req)
                raise httpx.HTTPStatusError("Payment Required", request=req, response=resp)

            async def aclose(self):
                return None

        adapter._async_client = _ErrClient()  # type: ignore[assignment]

        async def _fake_edge(text, adaptation, language_code, sample_rate):
            return TTSOutput(
                pcm_bytes=b"\x00\x00" * 160,
                mp3_bytes=b"ID3_MOCK_MP3",
                sample_rate=sample_rate,
                provider="edge_neural_tts",
                pace=adaptation.pace,
                tone=adaptation.tone,
            )

        adapter._async_edge_tts_fallback = _fake_edge  # type: ignore[method-assign]
        out = asyncio.run(
            adapter.async_synthesize_pcm(
                "வணக்கம்",
                EMOTION_ADAPTATIONS[EmotionState.CALM_FOCUSED],
                language_code="ta-IN",
                sample_rate=16000,
            )
        )
        self.assertEqual(out.provider, "edge_neural_tts")
        self.assertEqual(out.mp3_bytes, b"ID3_MOCK_MP3")
        self.assertGreater(adapter._sarvam_auth_blocked_until, 0.0)


if __name__ == "__main__":
    unittest.main()
