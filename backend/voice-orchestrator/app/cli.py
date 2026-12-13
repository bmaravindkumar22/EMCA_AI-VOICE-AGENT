"""Interactive Terminal Runner & Demo Suite for the Emotion-Assisted Emergency Voice Agent."""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
import struct
import sys

from app.adapters.audio_utils import synthesize_test_audio
from app.config import Settings
from app.legacy_ws import VoiceAgentServer, _encode_ws_frame, _read_ws_frame
from app.main import create_app
from app.models import EmotionState
from app.orchestrator import TurnOutcome, VoiceOrchestrator
from app.triage.prompts.emergency_prompt import build_emergency_system_prompt


def _supports_utf8() -> bool:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        return True
    except Exception:
        return False


def _color(text: str, code: str) -> str:
    if os.getenv("NO_COLOR"):
        return text
    return f"\033[{code}m{text}\033[0m"


def _state_badge(state: EmotionState) -> str:
    mapping = {
        EmotionState.CALM_FOCUSED: _color("CALM_FOCUSED (1.00x)", "32"),
        EmotionState.ANXIOUS_URGENT: _color("ANXIOUS_URGENT (0.92x)", "33"),
        EmotionState.HIGH_PANIC: _color("HIGH_PANIC (0.85x)", "31;1"),
        EmotionState.SHOCK_SILENT: _color("SHOCK_SILENT (0.88x)", "36;1"),
    }
    return mapping[state]


def _print_banner(settings: Settings) -> None:
    print("=" * 78)
    print(_color("  EMOTION-ASSISTED EMERGENCY MEDICAL VOICE AGENT (TERMINAL RUNNER)", "1;36"))
    print("=" * 78)
    print(
        f"  Default Lang: {settings.default_language} | Sample Rate: {settings.sample_rate}Hz | "
        f"Sarvam: {'LIVE' if settings.sarvam_configured else 'LOCAL_SIM'} | "
        f"Exotel SMS: {'LIVE' if settings.exotel_sms_configured else 'LOCAL_SIM'}"
    )
    print("-" * 78)


def _print_turn(outcome: TurnOutcome, caller_label: str | None = None, caller_text: str = "") -> None:
    if caller_label or caller_text:
        print(f"\n{_color('[CALLER]', '1;37')} {caller_label or ''} {caller_text}".strip())

    if outcome.barge_in_triggered:
        print(_color("  [VAD BARGE-IN] Caller spoke over TTS -> sent Exotel `clear` event", "35"))

    if outcome.assessment is not None:
        a = outcome.assessment
        ac = a.acoustic
        print(
            f"  {_color('[EMOTION]', '1;34')} {_state_badge(a.state)} | "
            f"score={a.combined_distress_score:.2f} conf={a.confidence:.2f} | "
            f"RMS={ac.rms_energy:.3f} peak={ac.peak_rms:.3f} F0={ac.f0_mean_hz:.0f}Hz "
            f"jitter={ac.f0_std_hz:.1f}Hz WPM={ac.estimated_wpm:.0f} sil={ac.silence_duration_s:.1f}s"
        )
        if a.lexical.matched_phrases:
            print(f"  {_color('[LEXICAL]', '34')} triggers={a.lexical.matched_phrases} flags={a.lexical.medical_flags}")

    for ev in outcome.events:
        if ev.event_type == "sms.sent":
            print(_color(f"  [TOOL -> SMS] {ev.payload.get('tool_call')}", "33"))
        elif ev.event_type == "incident.triage_updated":
            print(
                _color(
                    f"  [TOOL -> TRIAGE] {ev.payload.get('tool_call')} | "
                    f"severity={ev.payload.get('triage_severity')} | prep={ev.payload.get('hospital_prep')}",
                    "32",
                )
            )
        elif ev.event_type == "incident.location_locked":
            p = ev.payload
            print(_color(f"  [EVENT -> GPS LOCKED] {p['address_text']} ({p['lat']:.4f}, {p['lng']:.4f} +/-{p['accuracy_m']}m)", "1;32"))
        elif ev.event_type == "ambulance.assigned":
            p = ev.payload
            print(
                _color(
                    f"  [TOOL -> DISPATCH] {p['vehicle_number']} ({p['ambulance_type']}) | "
                    f"Driver: {p['driver_name']} ({p['driver_phone']}) | "
                    f"Dist: {p['distance_km']} km | ETA: {p['eta_minutes']} mins",
                    "1;32",
                )
            )

    if outcome.reply is not None:
        r = outcome.reply
        print(f"  {_color('[AGENT VOICE]', '1;32')} ({r.language} | pace={r.pace}x | tone={r.tone})")
        print(f"    Spoken : {r.text_spoken}")
        if r.text_english != r.text_spoken:
            print(f"    English: {r.text_english}")
        print(f"    Exotel : {len(outcome.outbound_exotel_frames)} media frames (320B-aligned PCM)")


def run_demo(mode: str, settings: Settings) -> None:
    """Run deterministic end-to-end terminal scenarios showcasing Sections 5.1, 5.2, and 5.3."""
    orch = VoiceOrchestrator(settings)
    _print_banner(settings)

    scenarios: list[str] = ["panic", "shock", "calm"] if mode == "all" else [mode]
    for name in scenarios:
        print(f"\n{_color(f'>>> DEMO SCENARIO: {name.upper()}', '1;35')}")
        session, start_outcome = orch.start_call(
            caller_phone="+919840099108",
            sample_rate=settings.sample_rate,
            language="ta-IN",
        )
        print(f"  Answered Exotel call {session.call_id} in {session.answer_latency_ms:.2f} ms (< 1000 ms SLA)")
        _print_turn(start_outcome)

        if name == "panic":
            pcm_panic = synthesize_test_audio("panic", duration_s=1.8, sample_rate=settings.sample_rate)
            t1 = orch.process_caller_turn(
                session.call_id,
                transcript_text="ஐயோ! ரத்தம் கொட்டுது! சீக்கிரம் வாங்க, மூச்சு விடல!",
                pcm_bytes=pcm_panic,
            )
            _print_turn(t1, "[Acoustic: Screaming PCM]", "ஐயோ! ரத்தம் கொட்டுது! சீக்கிரம் வாங்க, மூச்சு விடல!")

            t2 = orch.process_caller_turn(
                session.call_id,
                transcript_text="no",
                pcm_bytes=synthesize_test_audio("anxious", 1.6, settings.sample_rate),
            )
            _print_turn(t2, "[Acoustic: Anxious PCM]", "no")

            loc = orch.handle_location_webhook(
                token_or_call_id=session.triage.location_token or session.call_id,
                lat=13.0850,
                lng=80.2101,
                accuracy_m=7.5,
                address_text="Anna Nagar 2nd Avenue, Chennai",
            )
            _print_turn(loc)

            t3 = orch.process_caller_turn(
                session.call_id,
                transcript_text="what should i do now for the bleeding?",
                pcm_bytes=synthesize_test_audio("anxious", 1.6, settings.sample_rate),
            )
            _print_turn(t3, "[Acoustic: Anxious PCM]", "what should i do now for the bleeding?")

        elif name == "shock":
            t1 = orch.process_caller_turn(
                session.call_id,
                transcript_text="accident aayiduchu... enna panrathunne theriyala",
                pcm_bytes=synthesize_test_audio("anxious", 1.6, settings.sample_rate),
            )
            _print_turn(t1, "[Acoustic: Trembling PCM]", "accident aayiduchu... enna panrathunne theriyala")

            t2 = orch.process_silence_tick(session.call_id, silence_seconds=4.2)
            _print_turn(t2, "[Acoustic: >3.5s Silence]", "(caller frozen in shock)")

            loc = orch.handle_location_webhook(
                token_or_call_id=session.triage.location_token or session.call_id,
                lat=13.0620,
                lng=80.2480,
                accuracy_m=11.0,
                address_text="Nungambakkam High Road, Chennai",
            )
            _print_turn(loc)

        else:  # calm
            t1 = orch.process_caller_turn(
                session.call_id,
                transcript_text="There is a bike accident near Guindy signal, 2 people injured, both conscious and breathing.",
                pcm_bytes=synthesize_test_audio("calm", 1.8, settings.sample_rate),
            )
            _print_turn(t1, "[Acoustic: Steady PCM]", "There is a bike accident near Guindy signal, 2 people injured, both conscious and breathing.")

            t2 = orch.process_caller_turn(
                session.call_id,
                transcript_text="One has a leg fracture, no heavy bleeding.",
                pcm_bytes=synthesize_test_audio("calm", 1.6, settings.sample_rate),
            )
            _print_turn(t2, "[Acoustic: Steady PCM]", "One has a leg fracture, no heavy bleeding.")

            loc = orch.handle_location_webhook(
                token_or_call_id=session.triage.location_token or session.call_id,
                lat=13.0067,
                lng=80.2206,
                accuracy_m=6.0,
                address_text="Guindy Kathipara Flyover, Chennai",
            )
            _print_turn(loc)

        _print_triage_summary(orch, session.call_id)


def _print_triage_summary(orch: VoiceOrchestrator, call_id: str) -> None:
    r = orch.sessions[call_id].triage
    print("\n" + "-" * 78)
    print(_color("  LIVE TRIAGE & DISPATCH RECORD", "1;33"))
    print(f"  Call SID     : {r.exotel_call_sid} | Status: {r.status} | Lang: {r.language}")
    print(f"  Emotion      : {r.emotion_state.value} (score={r.emotion_score:.2f})")
    print(f"  Severity     : {r.triage_severity.value} | Prep: {r.hospital_prep_requirements}")
    print(f"  Conscious    : {r.consciousness_status} | Breathing: {r.breathing_status} | Bleeding: {r.bleeding_status}")
    print(f"  Injuries     : {r.suspected_injuries} | Patients: {r.patient_count} | Hazards: {r.hazards}")
    print(f"  SMS Link     : {r.location_url or 'Not sent'} | Location: {r.location_status} ({r.address_text or r.spoken_landmark or 'pending'})")
    if r.assigned_ambulance:
        a = r.assigned_ambulance
        print(f"  Ambulance    : {a.vehicle_number} ({a.ambulance_type}) | Driver: {a.driver_name} | ETA: {a.eta_minutes}m")
    print("-" * 78)


def run_interactive(settings: Settings) -> None:
    """Interactive terminal call simulator."""
    orch = VoiceOrchestrator(settings)
    _print_banner(settings)
    session, start_outcome = orch.start_call(
        caller_phone="+919876543210",
        sample_rate=settings.sample_rate,
        language=settings.default_language,
    )
    print(f"  Incoming call answered in {session.answer_latency_ms:.2f} ms -> Call ID: {session.call_id}")
    _print_turn(start_outcome)

    print("\nCommands:")
    print("  Type caller speech directly (Tamil, Tanglish, English, or Hindi)")
    print("  Prefix with /panic, /anxious, /calm, or /silent to attach matching acoustic audio")
    print("    e.g. `/panic ஐயோ ரத்தம் கொட்டுது` or `/silent` (simulates >3.5s silence)")
    print("  /gps      -> simulate caller tapping the SMS location link")
    print("  /status   -> view current live Triage & Hospital Prep record")
    print("  /prompt   -> view current Emotion-Assisted System Prompt (Section 5.3)")
    print("  /quit     -> end call and exit\n")

    while True:
        try:
            raw = input(_color("caller> ", "1;37")).strip()
        except (EOFError, KeyboardInterrupt):
            print("\nCall ended.")
            break

        if not raw:
            continue
        if raw in {"/quit", "/exit", "quit", "exit"}:
            _print_triage_summary(orch, session.call_id)
            break
        if raw == "/status":
            _print_triage_summary(orch, session.call_id)
            continue
        if raw == "/prompt":
            prompt_txt = build_emergency_system_prompt(
                session.triage.language,
                session.triage.emotion_state,
                session.triage,
            )
            print("\n" + _color(prompt_txt, "36") + "\n")
            continue
        if raw == "/gps":
            loc = orch.handle_location_webhook(
                token_or_call_id=session.triage.location_token or session.call_id,
                lat=13.0827,
                lng=80.2707,
                accuracy_m=7.0,
                address_text="Anna Salai, Chennai",
            )
            _print_turn(loc)
            continue
        if raw == "/silent":
            outcome = orch.process_silence_tick(session.call_id, silence_seconds=4.0)
            _print_turn(outcome, "[Acoustic: 4.0s Silence]", "")
            continue

        profile = "calm"
        text = raw
        for tag in ("/panic", "/anxious", "/calm"):
            if raw.startswith(tag):
                profile = tag[1:]
                text = raw[len(tag) :].strip()
                break

        pcm = synthesize_test_audio(profile, duration_s=1.8, sample_rate=settings.sample_rate)
        outcome = orch.process_caller_turn(session.call_id, transcript_text=text, pcm_bytes=pcm)
        _print_turn(outcome, f"[Acoustic: {profile}]", text)


async def run_ws_self_test(settings: Settings) -> int:
    """Start the local Exotel WebSocket server, run a live call handshake + media stream test, and verify."""
    server = VoiceAgentServer(VoiceOrchestrator(settings))
    host, port = await server.start("127.0.0.1", 0)
    print(f"Started in-process Exotel WS server at ws://{host}:{port}/ws/exotel")

    reader, writer = await asyncio.open_connection(host, port)
    ws_key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
    req = (
        f"GET /ws/exotel HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {ws_key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n"
    ).encode("utf-8")
    writer.write(req)
    await writer.drain()
    handshake_resp = await reader.readuntil(b"\r\n\r\n")
    assert b"101 Switching Protocols" in handshake_resp

    def send_masked_text(text: str) -> None:
        payload = text.encode("utf-8")
        mask = secrets.token_bytes(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        header = bytearray([0x81])
        n = len(payload)
        if n <= 125:
            header.append(0x80 | n)
        elif n <= 65535:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        writer.write(bytes(header) + mask + masked)

    # 1. Send Exotel start event
    send_masked_text(
        json.dumps(
            {
                "event": "start",
                "stream_sid": "ws-test-stream-1",
                "start": {
                    "call_sid": "ws-test-call-1",
                    "from": "+919840012345",
                    "media_format": {"sample_rate": 8000},
                },
            }
        )
    )
    await writer.drain()

    # Receive instant greeting media frame
    opcode, frame_bytes = await asyncio.wait_for(_read_ws_frame(reader), timeout=2.0)
    assert opcode == 0x1
    msg = json.loads(frame_bytes.decode("utf-8"))
    assert msg["event"] == "media"
    pcm_out = base64.b64decode(msg["media"]["payload"])
    assert len(pcm_out) % 320 == 0
    print(f"Verified instant Exotel greeting media frame ({len(pcm_out)} bytes, 320B-aligned)")

    # 2. Send stop and WS close frame, then shut down cleanly
    send_masked_text(json.dumps({"event": "stop", "stream_sid": "ws-test-stream-1"}))
    close_mask = secrets.token_bytes(4)
    writer.write(bytes([0x88, 0x80]) + close_mask)
    await writer.drain()
    try:
        await asyncio.wait_for(_read_ws_frame(reader), timeout=1.0)
    except Exception:
        pass
    writer.close()
    try:
        await writer.wait_closed()
    except Exception:
        pass
    server.server.close()  # type: ignore[union-attr]
    await server.server.wait_closed()  # type: ignore[union-attr]
    print("Exotel WebSocket self-test PASSED.")
    return 0


def main(argv: list[str] | None = None) -> int:
    _supports_utf8()
    parser = argparse.ArgumentParser(description="Emotion-Assisted Emergency Voice Agent Terminal Runner")
    parser.add_argument(
        "--demo",
        choices=["panic", "shock", "calm", "all"],
        help="Run a prebuilt end-to-end terminal demo scenario",
    )
    parser.add_argument("--serve", action="store_true", help="Start Exotel WebSocket + webhook server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for --serve")
    parser.add_argument("--port", type=int, default=8080, help="Bind port for --serve")
    parser.add_argument("--test-ws", action="store_true", help="Run live Exotel WebSocket self-test")
    args = parser.parse_args(argv)

    settings = Settings.from_env()

    if args.test_ws:
        return asyncio.run(run_ws_self_test(settings))

    if args.serve:
        import uvicorn

        print(f"Voice Agent Console : http://{args.host}:{args.port}/")
        print(f"Browser Mic WS      : ws://{args.host}:{args.port}/ws/voice")
        print(f"Exotel Voicebot WS  : ws://{args.host}:{args.port}/ws/exotel")
        print(f"EventBus Stream WS  : ws://{args.host}:{args.port}/ws/events")
        print(f"SMS Location Page   : http://{args.host}:{args.port}/l/<token>")
        fastapi_app = create_app(settings)
        try:
            uvicorn.run(fastapi_app, host=args.host, port=args.port, log_level="info")
        except KeyboardInterrupt:
            print("\nServer stopped.")
        return 0

    if args.demo:
        run_demo(args.demo, settings)
        return 0

    run_interactive(settings)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
