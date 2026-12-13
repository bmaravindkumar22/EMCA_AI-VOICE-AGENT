"""Phase 1 Speech & Chat Adapter: Sarvam AI Saaras STT + Bulbul TTS + Sarvam LLM (Section 7.1)."""

from __future__ import annotations

import base64
import io
import json
import logging
import math
import time
import urllib.request
import wave
from dataclasses import dataclass
from typing import Any

import httpx

from app.adapters.audio_utils import pcm16_from_floats, resample_pcm16
from app.config import Settings
from app.models import VoiceAdaptation

logger = logging.getLogger(__name__)


@dataclass
class STTResult:
    transcript: str
    language_code: str
    provider: str
    latency_ms: float = 0.0


@dataclass
class TTSOutput:
    pcm_bytes: bytes
    sample_rate: int
    provider: str
    pace: float
    tone: str
    latency_ms: float = 0.0
    mp3_bytes: bytes = b""


def wrap_pcm_as_wav(pcm_bytes: bytes, sample_rate: int = 8000) -> bytes:
    """Wrap raw 16-bit mono PCM bytes into a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def extract_pcm_from_wav(wav_bytes: bytes, target_sample_rate: int) -> bytes:
    """Decode WAV audio bytes to 16-bit mono PCM at target_sample_rate."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
        src_rate = wf.getframerate()
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()

    if sampwidth != 2:
        # Unsupported sample width; return raw frames as best effort
        return pcm

    if n_channels == 2:
        # Downmix stereo to mono by averaging L/R samples
        import array
        import sys

        arr = array.array("h")
        arr.frombytes(pcm[: len(pcm) - (len(pcm) % 4)])
        if sys.byteorder != "little":
            arr.byteswap()
        mono = array.array("h", ((arr[i] + arr[i + 1]) // 2 for i in range(0, len(arr), 2)))
        if sys.byteorder != "little":
            mono.byteswap()
        pcm = mono.tobytes()

    if src_rate != target_sample_rate:
        pcm = resample_pcm16(pcm, src_rate, target_sample_rate)
    return pcm


class SarvamSpeechAdapter:
    """Sarvam Saaras (STT) + Bulbul (TTS) + Chat Completions adapter for Tamil/Tanglish/Indic telephony."""

    STT_URL = "https://api.sarvam.ai/speech-to-text"
    TTS_URL = "https://api.sarvam.ai/text-to-speech"
    CHAT_URL = "https://api.sarvam.ai/v1/chat/completions"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._async_client: httpx.AsyncClient | None = None
        self._sarvam_auth_blocked_until: float = 0.0

    def _get_async_client(self) -> httpx.AsyncClient:
        if self._async_client is None or self._async_client.is_closed:
            self._async_client = httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=4.0))
        return self._async_client

    @staticmethod
    def _is_retryable_http_error(exc: Exception) -> bool:
        if isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
            return True
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code >= 500:
            return True
        return False

    async def aclose(self) -> None:
        if self._async_client is not None and not self._async_client.is_closed:
            await self._async_client.aclose()

    def build_tts_payload(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        language_code: str = "ta-IN",
        sample_rate: int = 8000,
    ) -> dict[str, Any]:
        """Build version-accurate payload for Sarvam Bulbul v3 vs v2."""
        pace = max(0.5, min(2.0, float(adaptation.pace)))
        model = self.settings.sarvam_tts_model
        supported_rates = (8000, 16000, 22050, 24000)
        tts_rate = min(supported_rates, key=lambda r: abs(r - sample_rate))

        if model.startswith("bulbul:v3"):
            state_val = adaptation.emotion_state.value
            tts_temp = 0.55 if state_val in {"HIGH_PANIC", "SHOCK_SILENT"} else 0.70
            return {
                "text": text,
                "target_language_code": language_code,
                "speaker": self.settings.sarvam_tts_speaker or "priya",
                "model": model,
                "pace": pace,
                "temperature": tts_temp,
                "speech_sample_rate": tts_rate,
            }

        # bulbul:v2 legacy schema
        return {
            "inputs": [text],
            "target_language_code": language_code,
            "speaker": self.settings.sarvam_tts_speaker or "meera",
            "model": model,
            "pace": pace,
            "pitch": adaptation.pitch_shift,
            "speech_sample_rate": tts_rate,
            "enable_preprocessing": True,
        }

    def build_stt_form_fields(self, language_code: str = "ta-IN") -> dict[str, str]:
        fields: dict[str, str] = {
            "model": self.settings.sarvam_stt_model,
            "language_code": language_code,
        }
        if self.settings.sarvam_stt_model.startswith(("saaras:v3", "saaras:v4")) and self.settings.sarvam_stt_mode:
            fields["mode"] = self.settings.sarvam_stt_mode
        return fields

    def _local_tts_stub(self, text: str, adaptation: VoiceAdaptation, sample_rate: int) -> TTSOutput:
        duration_s = max(0.4, min(2.4, len(text.split()) * 0.14 / max(0.5, adaptation.pace)))
        n_samples = int(duration_s * sample_rate)
        freq = 165.0 * (1.0 + adaptation.pitch_shift)
        samples = [0.12 * math.sin(2 * math.pi * freq * (i / sample_rate)) for i in range(n_samples)]
        return TTSOutput(
            pcm_bytes=pcm16_from_floats(samples),
            sample_rate=sample_rate,
            provider="local_tts_stub",
            pace=adaptation.pace,
            tone=adaptation.tone,
        )

    def transcribe_pcm(self, pcm_bytes: bytes, sample_rate: int = 8000, language_code: str = "ta-IN") -> str:
        """Synchronous STT via Sarvam Saaras REST API (used by sync callers/CLI)."""
        if not self.settings.sarvam_configured or not pcm_bytes:
            return ""

        wav_bytes = wrap_pcm_as_wav(pcm_bytes, sample_rate)
        boundary = "----SarvamBoundary7MA4YWxkTrZu0gW"
        parts: list[bytes] = []
        for field_name, field_val in self.build_stt_form_fields(language_code).items():
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{field_name}"\r\n\r\n'
                    f"{field_val}\r\n"
                ).encode("utf-8")
            )
        parts.extend(
            [
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
                    f"Content-Type: audio/wav\r\n\r\n"
                ).encode("utf-8"),
                wav_bytes,
                f"\r\n--{boundary}--\r\n".encode("utf-8"),
            ]
        )
        body = b"".join(parts)

        req = urllib.request.Request(
            self.STT_URL,
            data=body,
            headers={
                "api-subscription-key": self.settings.sarvam_api_key,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return str(data.get("transcript", "")).strip()
        except Exception as exc:
            logger.warning("Sarvam sync STT failed: %s", exc)
            return ""

    @staticmethod
    def _is_auth_or_quota_error(exc: Exception) -> bool:
        return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {401, 402, 403}

    async def _async_edge_tts_fallback(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        language_code: str,
        sample_rate: int,
    ) -> TTSOutput | None:
        """Free neural TTS fallback via edge-tts when Sarvam TTS & Polly are unavailable."""
        if not text.strip():
            return None
        try:
            import edge_tts
        except ImportError:
            return None

        if language_code.startswith("ta"):
            voice = "ta-IN-PallaviNeural"
        elif language_code.startswith("hi"):
            voice = "hi-IN-SwaraNeural"
        else:
            voice = "en-IN-NeerjaNeural"

        rate_pct = int(round((max(0.6, min(1.5, float(adaptation.pace))) - 1.0) * 100))
        rate_str = f"{rate_pct:+d}%"
        t0 = time.perf_counter()
        try:
            comm = edge_tts.Communicate(text, voice=voice, rate=rate_str)
            mp3_chunks: list[bytes] = []
            async for item in comm.stream():
                if item.get("type") == "audio" and item.get("data"):
                    mp3_chunks.append(item["data"])
            mp3_bytes = b"".join(mp3_chunks)
            if not mp3_bytes:
                return None
            # Keep matching-duration silence PCM for Exotel 320B framing & playback duration tracking
            stub = self._local_tts_stub(text, adaptation, sample_rate)
            return TTSOutput(
                pcm_bytes=stub.pcm_bytes,
                mp3_bytes=mp3_bytes,
                sample_rate=sample_rate,
                provider="edge_neural_tts",
                pace=adaptation.pace,
                tone=adaptation.tone,
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        except Exception as exc:
            logger.warning("Edge neural TTS fallback failed: %s: %r", type(exc).__name__, exc)
            return None

    async def async_transcribe_pcm(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 8000,
        language_code: str = "ta-IN",
    ) -> STTResult:
        """Non-blocking async STT via Sarvam Saaras."""
        if not self.settings.sarvam_configured or not pcm_bytes:
            return STTResult(transcript="", language_code=language_code, provider="unconfigured")
        if time.monotonic() < self._sarvam_auth_blocked_until:
            return STTResult(transcript="", language_code=language_code, provider="sarvam_error")

        t0 = time.perf_counter()
        wav_bytes = wrap_pcm_as_wav(pcm_bytes, sample_rate)
        client = self._get_async_client()
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = await client.post(
                    self.STT_URL,
                    headers={"api-subscription-key": self.settings.sarvam_api_key},
                    data=self.build_stt_form_fields(language_code),
                    files={"file": ("audio.wav", wav_bytes, "audio/wav")},
                )
                resp.raise_for_status()
                data = resp.json()
                return STTResult(
                    transcript=str(data.get("transcript", "")).strip(),
                    language_code=str(data.get("language_code") or language_code),
                    provider=f"sarvam_{self.settings.sarvam_stt_model}",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                )
            except Exception as exc:
                last_exc = exc
                if self._is_auth_or_quota_error(exc):
                    self._sarvam_auth_blocked_until = time.monotonic() + 60.0
                    break
                if attempt == 0 and self._is_retryable_http_error(exc):
                    continue
                break
        logger.warning("Sarvam async STT failed: %s: %r", type(last_exc).__name__, last_exc)
        return STTResult(transcript="", language_code=language_code, provider="sarvam_error")

    def synthesize_pcm(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        language_code: str = "ta-IN",
        sample_rate: int = 8000,
    ) -> TTSOutput:
        """Synchronous TTS via Sarvam Bulbul with local sine-stub fallback."""
        if self.settings.sarvam_configured and text.strip():
            payload_obj = self.build_tts_payload(text, adaptation, language_code, sample_rate)
            req = urllib.request.Request(
                self.TTS_URL,
                data=json.dumps(payload_obj).encode("utf-8"),
                headers={
                    "api-subscription-key": self.settings.sarvam_api_key,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                t0 = time.perf_counter()
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    raw_wav = base64.b64decode(data["audios"][0])
                    pcm = extract_pcm_from_wav(raw_wav, sample_rate)
                    return TTSOutput(
                        pcm_bytes=pcm,
                        sample_rate=sample_rate,
                        provider="sarvam_bulbul",
                        pace=adaptation.pace,
                        tone=adaptation.tone,
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    )
            except Exception as exc:
                logger.warning("Sarvam sync TTS failed, falling back to local stub: %s", exc)

        return self._local_tts_stub(text, adaptation, sample_rate)

    async def async_synthesize_pcm(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        language_code: str = "ta-IN",
        sample_rate: int = 8000,
    ) -> TTSOutput:
        """Non-blocking async TTS via Sarvam Bulbul with local stub fallback."""
        if not self.settings.sarvam_configured or not text.strip():
            return self._local_tts_stub(text, adaptation, sample_rate)

        t0 = time.perf_counter()
        payload_obj = self.build_tts_payload(text, adaptation, language_code, sample_rate)
        client = self._get_async_client()
        last_exc: Exception | None = None
        if time.monotonic() >= self._sarvam_auth_blocked_until:
            for attempt in range(2):
                try:
                    resp = await client.post(
                        self.TTS_URL,
                        headers={
                            "api-subscription-key": self.settings.sarvam_api_key,
                            "Content-Type": "application/json",
                        },
                        json=payload_obj,
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    raw_wav = base64.b64decode(data["audios"][0])
                    pcm = extract_pcm_from_wav(raw_wav, sample_rate)
                    return TTSOutput(
                        pcm_bytes=pcm,
                        sample_rate=sample_rate,
                        provider="sarvam_bulbul",
                        pace=adaptation.pace,
                        tone=adaptation.tone,
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    )
                except Exception as exc:
                    last_exc = exc
                    if self._is_auth_or_quota_error(exc):
                        self._sarvam_auth_blocked_until = time.monotonic() + 60.0
                        break
                    if attempt == 0 and self._is_retryable_http_error(exc):
                        continue
                    break
            logger.warning("Sarvam async TTS failed, falling back: %s: %r", type(last_exc).__name__, last_exc)

        edge_res = await self._async_edge_tts_fallback(text, adaptation, language_code, sample_rate)
        if edge_res is not None:
            return edge_res
        return self._local_tts_stub(text, adaptation, sample_rate)

    async def async_chat_completion(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 160,
        temperature: float = 0.2,
    ) -> str | None:
        """Non-blocking Sarvam LLM chat completion call."""
        if not self.settings.sarvam_configured or time.monotonic() < self._sarvam_auth_blocked_until:
            return None
        client = self._get_async_client()
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                resp = await client.post(
                    self.CHAT_URL,
                    headers={
                        "Content-Type": "application/json",
                        "api-subscription-key": self.settings.sarvam_api_key,
                    },
                    json={
                        "model": self.settings.sarvam_llm_model,
                        "messages": messages,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                content = (data["choices"][0]["message"].get("content") or "").strip()
                return content or None
            except Exception as exc:
                last_exc = exc
                if self._is_auth_or_quota_error(exc):
                    self._sarvam_auth_blocked_until = time.monotonic() + 60.0
                    break
                if attempt == 0 and self._is_retryable_http_error(exc):
                    continue
                break
        logger.warning("Sarvam async chat completion failed: %s: %r", type(last_exc).__name__, last_exc)
        return None

    async def async_stream_chat_completion(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 140,
        temperature: float = 0.35,
    ):
        """Stream token deltas from Sarvam LLM SSE endpoint for low-latency clause TTS."""
        if not self.settings.sarvam_configured or time.monotonic() < self._sarvam_auth_blocked_until:
            return
        client = self._get_async_client()
        for attempt in range(2):
            yielded_any = False
            try:
                async with client.stream(
                    "POST",
                    self.CHAT_URL,
                    headers={
                        "Content-Type": "application/json",
                        "api-subscription-key": self.settings.sarvam_api_key,
                    },
                    json={
                        "model": self.settings.sarvam_llm_model,
                        "messages": messages,
                        "max_tokens": max_tokens,
                        "temperature": temperature,
                        "stream": True,
                    },
                ) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            obj = json.loads(data_str)
                        except Exception:
                            continue
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta", {}).get("content")
                        if delta:
                            yielded_any = True
                            yield delta
                return
            except Exception as exc:
                if self._is_auth_or_quota_error(exc):
                    self._sarvam_auth_blocked_until = time.monotonic() + 60.0
                    logger.warning("Sarvam async stream chat auth/quota error: %s: %r", type(exc).__name__, exc)
                    return
                if attempt == 0 and not yielded_any and self._is_retryable_http_error(exc):
                    continue
                logger.warning("Sarvam async stream chat failed: %s: %r", type(exc).__name__, exc)
                return
