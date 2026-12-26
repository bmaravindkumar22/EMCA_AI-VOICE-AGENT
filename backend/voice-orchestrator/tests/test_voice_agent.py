"""Voice agent behaviour with the outside services faked, including what happens when they fail."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import tokens
from app.adapters.audio_utils import synthesize_test_audio
from app.adapters.sarvam_stt_tts import STTResult, TTSOutput
from app.config import Settings
from app.errors import ConfigError, ProviderError
from app.main import create_app
from app.orchestrator import VoiceOrchestrator

LLM_JSON = json.dumps(
    {
        "spoken": "நோயாளி பேசுறாங்களா?",
        "english": "Is the patient talking?",
        "caller_english": "There is a lot of bleeding",
        "triage_updates": {"bleeding_status": "HEAVY"},
    }
)


def fake_orchestrator() -> VoiceOrchestrator:
    orch = VoiceOrchestrator(Settings(
        public_base_url="https://sos.example.in", auth_secret="a" * 32, service_key="s" * 32,
        exotel_stream_user="exotel", exotel_stream_password="stream-pass",
    ))
    audio = TTSOutput(pcm_bytes=b"\0" * 1600, sample_rate=8000, provider="sarvam_bulbul", pace=1.0, tone="t")
    orch.sarvam.async_synthesize_pcm = AsyncMock(return_value=audio)
    orch.sarvam.async_transcribe_pcm = AsyncMock(
        return_value=STTResult("ரத்தம் கொட்டுது", "ta-IN", "sarvam")
    )
    orch.sarvam.async_chat_completion = AsyncMock(return_value=LLM_JSON)
    orch.tools.sms_client.send_location_link = AsyncMock()
    orch.tools.sms_client.delivery_failure = AsyncMock(return_value="")
    orch.sms_check_delays = (0,)
    for name in ("locate_landmark", "location_link", "create_incident", "attach_token", "patch_triage", "append_transcript", "submit_location"):
        setattr(orch.dispatch_client, name, AsyncMock())
    return orch


async def settle(orch: VoiceOrchestrator) -> None:
    while orch._tasks:
        await asyncio.gather(*list(orch._tasks))


def reply_prompt(orch: VoiceOrchestrator) -> str:
    """The system prompt of the last reply request (the place is read by a separate request)."""
    prompts = [c.args[0][0]["content"] for c in orch.sarvam.async_chat_completion.await_args_list]
    return [p for p in prompts if not p.startswith("An emergency caller")][-1]


def errors(session) -> list[str]:
    return [e.payload["service"] for e in session.events if e.event_type == "system.error"]


class TestVoiceAgent(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.orch = fake_orchestrator()
        self.session, self.start = await self.orch.async_start_call(call_id="c1", caller_phone="+919800000000")

    async def asyncTearDown(self) -> None:
        await self.orch.aclose()

    async def test_turn_uses_llm_and_syncs_dispatch(self) -> None:
        out = await self.orch.async_process_caller_turn("c1", transcript_text="ரத்தம் கொட்டுது")
        await settle(self.orch)
        self.assertEqual(out.reply.text_spoken, "நோயாளி பேசுறாங்களா?")
        self.assertEqual(self.session.transcript[1].text_english, "There is a lot of bleeding")
        self.assertEqual(self.session.triage.bleeding_status, "HEAVY")
        self.assertTrue(self.session.triage.sms_sent)
        self.orch.dispatch_client.patch_triage.assert_awaited()

    async def test_prompt_forbids_claiming_an_ambulance_before_one_is_assigned(self) -> None:
        self.session.triage.spoken_landmark = "Tower Park"
        await self.orch.async_process_caller_turn("c1", transcript_text="ambulance?")
        prompt = reply_prompt(self.orch)
        self.assertIn("NO ambulance has been sent", prompt)

    async def test_llm_failure_is_reported_with_no_scripted_reply(self) -> None:
        self.orch.sarvam.async_chat_completion.side_effect = ProviderError("sarvam_llm", "HTTP 403")
        out = await self.orch.async_process_caller_turn("c1", transcript_text="ரத்தம் கொட்டுது")
        self.assertIsNone(out.reply)
        self.assertEqual(errors(self.session), ["sarvam_llm"])
        self.assertEqual(self.session.triage.bleeding_status, "HEAVY")

    async def test_non_json_llm_reply_is_an_error(self) -> None:
        self.orch.sarvam.async_chat_completion.return_value = "hello there"
        out = await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertIsNone(out.reply)
        self.assertEqual(len(errors(self.session)), 1)

    async def test_voice_failure_sends_no_audio(self) -> None:
        self.orch.sarvam.async_synthesize_pcm.side_effect = ProviderError("sarvam_tts", "HTTP 403")
        out = await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertIsNone(out.tts)
        self.assertEqual(out.outbound_exotel_frames, [])
        self.assertIn("sarvam_tts", errors(self.session))

    async def test_failed_sms_is_not_marked_sent(self) -> None:
        self.orch.tools.sms_client.send_location_link.side_effect = ProviderError("exotel_sms", "HTTP 400")
        await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertFalse(self.session.triage.sms_sent)
        self.assertEqual(len(errors(self.session)), 1)
        self.assertIn("could NOT be sent", reply_prompt(self.orch))

    async def test_only_sustained_speech_interrupts_the_agent(self) -> None:
        def frame(pcm: bytes) -> str:
            return json.dumps({"event": "media", "media": {"payload": base64.b64encode(pcm).decode()}})

        speech = synthesize_test_audio("anxious", 1.0, 8000)
        self.session.mark_bot_speaking(b"\0" * 160000, sample_rate=8000)
        _, out = await self.orch.async_process_exotel_ws_message(frame(speech[:1600]), "c1")
        self.assertEqual(out, [])
        sent: list[str] = []
        for i in range(1600, len(speech), 1600):
            sent += (await self.orch.async_process_exotel_ws_message(frame(speech[i : i + 1600]), "c1"))[1]
        self.assertEqual([json.loads(f)["event"] for f in sent], ["clear"])

    async def test_sms_is_not_retried_forever(self) -> None:
        self.orch.tools.sms_client.send_location_link.side_effect = ProviderError("exotel_sms", "HTTP 403")
        for _ in range(4):
            await self.orch.async_process_caller_turn("c1", transcript_text="help")
        await settle(self.orch)
        self.assertEqual(self.orch.tools.sms_client.send_location_link.await_count, 2)
        notes = [t for t in self.session.transcript if t.speaker == "SYSTEM" and "SMS" in t.text_original]
        self.assertLessEqual(len(notes), 1)
        self.assertIn("never mention an SMS", reply_prompt(self.orch))

    async def test_critical_call_without_a_pin_alerts_the_desk_once(self) -> None:
        self.session.triage.spoken_landmark = "Madurai Bridge"
        for _ in range(2):
            await self.orch.async_process_caller_turn("c1", transcript_text="blood loss romba irukku")
            await settle(self.orch)
        urgent = [t for t in self.session.transcript if t.text_original.startswith("URGENT")]
        self.assertEqual(len(urgent), 1)
        self.assertIn("Madurai Bridge", urgent[0].text_original)
        self.assertTrue(self.session.triage.desk_alerted)
        self.assertIn("LIFE IN DANGER NOW", reply_prompt(self.orch))
        self.assertEqual(self.orch.sarvam.async_synthesize_pcm.await_args.kwargs["adaptation"].pace, 1.12)

    async def test_reply_is_held_back_while_the_caller_is_still_talking(self) -> None:
        published = []
        self.orch._publish_outcome = lambda call_id, outcome: published.append(outcome)
        self.session.voiced_bytes = self.session.sample_rate * 2
        await self.orch._run_phone_turn("c1", b"\0" * 3200)
        self.session.voiced_bytes = 0
        await self.orch._run_phone_turn("c1", b"\0" * 3200)
        self.assertEqual(published[0].outbound_exotel_frames, [])
        self.assertTrue(published[1].outbound_exotel_frames)

    async def test_an_empty_reply_is_asked_for_once_more(self) -> None:
        self.orch.sarvam.async_chat_completion = AsyncMock(side_effect=['{"" : ""}', LLM_JSON])
        out = await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertEqual(out.reply.text_spoken, "நோயாளி பேசுறாங்களா?")

    async def test_an_sms_rejected_after_sending_counts_as_not_sent(self) -> None:
        self.orch.tools.sms_client.delivery_failure.return_value = "DLT_ENTITY_NOT_FOUND"
        await self.orch.async_process_caller_turn("c1", transcript_text="help")
        await settle(self.orch)
        self.assertFalse(self.session.triage.sms_sent)
        notes = [c.args[1].text_original for c in self.orch.dispatch_client.append_transcript.await_args_list]
        self.assertTrue(any("SMS could not be sent" in n for n in notes))
        await self.orch.async_process_caller_turn("c1", transcript_text="no sms")
        self.assertIn("never mention an SMS", reply_prompt(self.orch))

    async def test_caller_link_shows_the_trip_after_a_restart(self) -> None:
        self.orch.dispatch_client.location_link.return_value = {"language": "ta-IN", "tracking": {"stage": "on_the_way"}}
        with TestClient(create_app(self.orch.settings, self.orch)) as client:
            self.assertEqual(client.get("/api/v1/location-link/gone").json()["tracking"]["stage"], "on_the_way")
            self.orch.dispatch_client.location_link.side_effect = ProviderError("dispatch_api", "x: HTTP 404 no")
            self.assertEqual(client.get("/api/v1/location-link/gone").status_code, 404)

    async def test_a_failed_sms_does_not_release_a_phone_call(self) -> None:
        self.session.is_phone = True
        self.orch.tools.sms_client.send_location_link.side_effect = ProviderError("exotel_sms", "HTTP 403")
        await self.orch.async_process_caller_turn("c1", transcript_text="help")
        await settle(self.orch)
        self.assertEqual(errors(self.session), ["exotel_sms"])
        self.assertFalse(self.session.handoff.is_set())

    async def test_with_sms_off_the_named_place_brings_an_ambulance(self) -> None:
        self.session.triage.sms_disabled = True
        self.session.triage.spoken_landmark = "Anna Nagar Tower Park"
        self.orch.dispatch_client.locate_landmark.return_value = {
            "found": True, "name": "Anna Nagar Tower Park", "lat": 13.08, "lng": 80.21}
        await self.orch.async_process_caller_turn("c1", transcript_text="help")
        await settle(self.orch)
        self.orch.tools.sms_client.send_location_link.assert_not_awaited()
        self.assertEqual(self.session.triage.location_status, "MANUAL")
        self.assertIn("Anna Nagar Tower Park", self.session.transcript[-1].text_original)
        await self.orch.async_notify_dispatch_assigned("c1", {"vehicle_number": "TN-01-EM-1081",
                                                             "driver_name": "Karthik", "eta_seconds": 420})
        self.assertIn("T N, 0 1, E M, 1 0 8 1", self.session.transcript[-1].text_original)

    async def test_a_place_that_is_not_on_the_map_is_asked_again(self) -> None:
        self.session.triage.sms_disabled = True
        self.session.triage.spoken_landmark = "Mochur"
        self.orch.dispatch_client.locate_landmark.return_value = {"found": False}
        for _ in range(2):
            await self.orch.async_process_caller_turn("c1", transcript_text="help")
            await settle(self.orch)
        self.assertEqual(self.orch.dispatch_client.locate_landmark.await_count, 1)
        self.assertIn("could NOT be found", reply_prompt(self.orch))

    async def test_forty_injured_is_counted_and_the_desk_told_once(self) -> None:
        for _ in range(2):
            await self.orch.async_process_caller_turn("c1", transcript_text="bus கவுந்துருச்சு, 40 பேர் காயம்")
            await settle(self.orch)
        self.assertEqual(self.session.triage.patient_count, 40)
        self.assertEqual(sum(t.text_original.startswith("MANY INJURED") for t in self.session.transcript), 1)
        self.assertIn("call 108", reply_prompt(self.orch))

    async def test_no_promise_of_help_before_an_ambulance_is_assigned(self) -> None:
        self.orch.sarvam.async_chat_completion = AsyncMock(return_value=json.dumps(
            {"spoken": "சரிங்க. உதவி சீக்கிரம் வந்துடும்.", "english": "Okay. Help will arrive soon."}))
        out = await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertNotIn("வந்துடும்", out.reply.text_spoken)
        self.assertIn("assign", out.reply.text_spoken)

    async def test_the_place_is_read_by_its_own_request(self) -> None:
        self.session.triage.sms_disabled = True
        self.orch.dispatch_client.locate_landmark.return_value = {"found": False}
        async def answer(messages, **_):
            if messages[0]["content"].startswith("An emergency caller"):
                return '{"area": "Maduravoyal", "landmark": "Murugan temple"}'
            return LLM_JSON

        self.orch.sarvam.async_chat_completion = AsyncMock(side_effect=answer)
        await self.orch.async_process_caller_turn("c1", transcript_text="முருகர் கோவில் பக்கத்துல இருக்கு")
        await settle(self.orch)
        self.orch.dispatch_client.locate_landmark.assert_awaited_once_with("c1", "Murugan temple", "Maduravoyal")

    async def _assign(self, breathing: str) -> str:
        self.session.is_phone = True
        self.session.triage.breathing_status = breathing
        with patch("app.orchestrator.CLOSE_AFTER_QUIET_S", 0.0):
            out = await self.orch.async_notify_dispatch_assigned("c1", {"vehicle_number": "TN-01-EM-1081", "eta_minutes": 5})
            await settle(self.orch)
        return out.reply.text_spoken

    async def test_the_call_is_wound_up_after_the_vehicle_number(self) -> None:
        spoken = await self._assign("BREATHING")
        self.assertIn("call-அ வைக்கிறேன்", spoken)
        self.assertTrue(self.session.hangup.is_set())
        with TestClient(create_app(self.orch.settings, self.orch)) as client:
            self.assertEqual(client.get("/api/v1/exotel/next?CallSid=c1", follow_redirects=False).status_code, 302)
            self.assertEqual(client.get("/api/v1/exotel/next?CallSid=other").status_code, 200)

    async def test_the_line_stays_open_for_someone_not_breathing(self) -> None:
        spoken = await self._assign("NOT_BREATHING")
        self.assertNotIn("வைக்கிறேன்", spoken)
        self.assertFalse(self.session.hangup.is_set())

    async def test_after_repeated_tries_the_desk_takes_over(self) -> None:
        self.session.is_phone = True
        self.session.triage.sms_disabled = True
        for n in range(6):
            self.assertFalse(self.session.handoff.is_set(), n)
            await self.orch.async_process_caller_turn("c1", transcript_text="ஆ")
        await settle(self.orch)
        self.assertTrue(self.session.handoff.is_set())
        self.assertIn("108", self.session.transcript[-1].text_original)

    async def test_speaking_over_the_agent_stops_it(self) -> None:
        speech = synthesize_test_audio("anxious", 1.0, 8000)
        self.session.mark_bot_speaking(b"\0" * 160000)
        sent: list[str] = []
        for i in range(0, len(speech), 1600):
            frame = {"event": "media", "media": {"payload": base64.b64encode(speech[i : i + 1600]).decode()}}
            sent += (await self.orch.async_process_exotel_ws_message(json.dumps(frame), "c1"))[1]
        self.assertTrue(any(json.loads(f)["event"] == "clear" for f in sent))
        stopped = [e for e in self.session.events if e.event_type == "agent.interrupted"]
        self.assertEqual(stopped[0].payload["stopReason"], "INTERRUPTED")

    async def test_asking_for_english_switches_the_call(self) -> None:
        self.orch.sarvam.async_transcribe_pcm.return_value = STTResult("English-ல பேசுங்க", "ta-IN", "sarvam")
        await self.orch.async_process_caller_turn("c1", pcm_bytes=b"\0" * 6400)
        self.assertEqual(self.session.triage.language, "en-IN")
        self.assertEqual(self.orch.sarvam.async_synthesize_pcm.await_args.kwargs["language_code"], "en-IN")
        self.assertIn("English only", reply_prompt(self.orch))

    async def test_a_sentence_in_hindi_switches_but_one_word_does_not(self) -> None:
        heard = {"unknown": STTResult("okay", "en-IN", "sarvam"), "ta-IN": STTResult("ஓகே சரி", "ta-IN", "sarvam")}

        async def transcribe(_pcm, sample_rate, language_code):
            return heard[language_code]

        self.orch.sarvam.async_transcribe_pcm = AsyncMock(side_effect=transcribe)
        await self.orch.async_process_caller_turn("c1", pcm_bytes=b"\0" * 6400)
        self.assertEqual(self.session.triage.language, "ta-IN")
        heard["unknown"] = STTResult("यहाँ accident हो गया है", "hi-IN", "sarvam")
        await self.orch.async_process_caller_turn("c1", pcm_bytes=b"\0" * 6400)
        self.assertEqual(self.session.triage.language, "hi-IN")

    async def test_an_empty_json_reply_is_asked_again_in_plain_words(self) -> None:
        async def answer(messages, json_mode=False):
            return "{}" if json_mode else "அவங்க எங்க இருக்காங்க?"

        self.orch.sarvam.async_chat_completion = AsyncMock(side_effect=answer)
        out = await self.orch.async_process_caller_turn("c1", transcript_text="Accident ஆச்சு.")
        self.assertEqual(out.reply.text_spoken, "அவங்க எங்க இருக்காங்க?")
        self.assertEqual(errors(self.session), [])

    async def test_no_compressions_for_someone_only_unconscious(self) -> None:
        self.orch.sarvam.async_chat_completion = AsyncMock(return_value=json.dumps(
            {"spoken": "அவங்க நெஞ்சு மேல கைய வச்சு வேகமா அழுத்துங்க. நிறுத்தாதீங்க!", "english": "Press hard."}))
        out = await self.orch.async_process_caller_turn("c1", transcript_text="சுய நினைவு இல்ல")
        self.assertNotIn("அழுத்துங்க", out.reply.text_spoken)
        self.assertIn("மூச்சு விடுறாங்களா", out.reply.text_spoken)
        self.session.triage.breathing_status = "NOT_BREATHING"
        out = await self.orch.async_process_caller_turn("c1", transcript_text="மூச்சு இல்ல")
        self.assertIn("அழுத்துங்க", out.reply.text_spoken)

    async def test_the_first_sentence_is_sent_before_the_rest(self) -> None:
        self.session.is_phone = True
        self.session.mark_bot_playback_done()
        _, queue = self.orch.subscribe_outcomes("c1")
        self.orch.sarvam.async_chat_completion = AsyncMock(return_value=json.dumps(
            {"spoken": "சரிங்க, கேட்டேன். அவங்க மூச்சு விடுறாங்களா?", "english": "Okay. Are they breathing?"}))
        out = await self.orch.async_process_caller_turn("c1", transcript_text="help")
        self.assertTrue(queue.get_nowait().outbound_exotel_frames)  # sentence one, already on its way
        self.assertTrue(out.outbound_exotel_frames)  # sentence two
        spoken = [c.kwargs["text"] for c in self.orch.sarvam.async_synthesize_pcm.await_args_list[-2:]]
        self.assertEqual(sorted(spoken), sorted(["சரிங்க, கேட்டேன்.", "அவங்க மூச்சு விடுறாங்களா?"]))

    async def test_a_click_or_a_filler_gets_no_reply(self) -> None:
        click = b"\0" * 640
        self.session.voiced_bytes = len(click)
        self.session.clear_voiced_bytes = len(click)
        self.session.silence_bytes = 10**6
        self.assertEqual(self.orch._collect_utterance(self.session, click, False), b"")
        self.orch.sarvam.async_transcribe_pcm.return_value = STTResult("ஆ.", "ta-IN", "sarvam")
        out = await self.orch.async_process_caller_turn("c1", pcm_bytes=click)
        self.assertIsNone(out.reply)

    async def test_location_rejected_by_dispatch_is_not_accepted(self) -> None:
        self.orch.dispatch_client.submit_location.side_effect = ProviderError("dispatch_api", "down")
        with self.assertRaises(ProviderError):
            await self.orch.async_handle_location_webhook("c1", 13.0, 80.2, 5.0, "x")
        self.assertEqual(self.session.triage.location_status, "PENDING")
        self.assertIsNone(self.session.triage.assigned_ambulance)

    async def test_phone_audio_is_cut_at_the_pause(self) -> None:
        def frame(pcm: bytes) -> str:
            return json.dumps({"event": "media", "media": {"payload": base64.b64encode(pcm).decode()}})

        self.session.mark_bot_playback_done()  # the greeting has finished
        speech = synthesize_test_audio("anxious", 1.0, 8000)
        for i in range(0, len(speech), 1600):
            await self.orch.async_process_exotel_ws_message(frame(speech[i : i + 1600]), "c1")
        self.orch.sarvam.async_transcribe_pcm.assert_not_awaited()
        for _ in range(20):  # 2 s of quiet, more than any sensitivity needs
            await self.orch.async_process_exotel_ws_message(frame(b"\0" * 1600), "c1")
        await settle(self.orch)
        self.orch.sarvam.async_transcribe_pcm.assert_awaited_once()


class TestServer(unittest.TestCase):
    def test_private_routes_need_a_key(self) -> None:
        orch = fake_orchestrator()
        with TestClient(create_app(orch.settings, orch)) as client:
            self.assertEqual(client.get("/api/v1/sessions").status_code, 401)
            self.assertEqual(client.get("/api/v1/diagnostics").status_code, 401)
            staff = tokens.issue({"sub": "desk", "role": "staff"}, "a" * 32, 60)
            driver = tokens.issue({"sub": "d1", "role": "driver"}, "a" * 32, 60)
            self.assertEqual(client.get("/api/v1/sessions", headers={"Authorization": f"Bearer {staff}"}).status_code, 200)
            self.assertEqual(client.get("/api/v1/sessions", headers={"Authorization": f"Bearer {driver}"}).status_code, 401)
            self.assertEqual(client.get("/api/v1/sessions", headers={"X-Service-Key": "s" * 32}).status_code, 200)
            for path in ("/ws/exotel", "/ws/voice", "/ws/events"):
                with self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect(path) as ws:
                        ws.receive_text()

    def test_phone_call_is_released_when_the_agent_fails(self) -> None:
        orch = fake_orchestrator()
        orch.sarvam.async_synthesize_pcm.side_effect = ProviderError("sarvam_tts", "HTTP 403")
        basic = base64.b64encode(b"exotel:stream-pass").decode()
        start = {"event": "start", "stream_sid": "s1",
                 "start": {"call_sid": "c9", "from": "+919800000000", "media_format": {"sample_rate": "8000"}}}
        with TestClient(create_app(orch.settings, orch)) as client:
            with client.websocket_connect("/ws/exotel", headers={"Authorization": f"Basic {basic}"}) as ws:
                ws.send_text(json.dumps(start))
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_text()
        self.assertTrue(orch.sessions["c9"].handoff.is_set())

    def test_location_page_and_failed_submit(self) -> None:
        orch = fake_orchestrator()
        orch.dispatch_client.submit_location.side_effect = ProviderError("dispatch_api", "down")
        with TestClient(create_app(orch.settings, orch)) as client:
            self.assertIn("shareBtn", client.get("/l/abc").text)
            self.assertEqual(client.get("/src/main.js").status_code, 200)
            self.assertIn("Voice agent test call", client.get("/").text)
            body = {"lat": 13.0, "lng": 80.2}
            self.assertEqual(client.post("/api/v1/location-link/nope", json=body).status_code, 502)
            orch.dispatch_client.submit_location.side_effect = ProviderError("dispatch_api", "x: HTTP 404 no")
            self.assertEqual(client.post("/api/v1/location-link/nope", json=body).status_code, 404)

    def test_startup_refuses_missing_settings(self) -> None:
        with self.assertRaises(ConfigError):
            Settings().require_runtime()


if __name__ == "__main__":
    unittest.main()
