"""Phase 1 Speech & Chat Adapter: Sarvam AI Saaras STT + Bulbul TTS + Sarvam LLM (Section 7.1)."""

from __future__ import annotations

import base64
import io
import time
import wave
from dataclasses import dataclass
from typing import Any

import httpx

from app.adapters.audio_utils import resample_pcm16
from app.config import Settings
from app.errors import ProviderError
from app.models import VoiceAdaptation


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
        raise ValueError(f"unsupported WAV sample width: {sampwidth}")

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

        if model.startswith(("bulbul:v3", "bulbul:v4")):
            state_val = adaptation.emotion_state.value
            tts_temp = 0.4 if state_val in {"HIGH_PANIC", "SHOCK_SILENT"} else 0.5  # low keeps the voice even and calm
            return {
                "text": text,
                "target_language_code": language_code,
                "speaker": self.settings.sarvam_tts_speaker,
                "model": model,
                "pace": pace,
                "temperature": tts_temp,
                "speech_sample_rate": tts_rate,
            }

        # bulbul:v2 legacy schema
        return {
            "inputs": [text],
            "target_language_code": language_code,
            "speaker": self.settings.sarvam_tts_speaker,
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

    @staticmethod
    def _error(service: str, exc: Exception) -> ProviderError:
        if isinstance(exc, httpx.HTTPStatusError):
            return ProviderError(service, f"HTTP {exc.response.status_code} {exc.response.text[:300]}")
        return ProviderError(service, f"{type(exc).__name__}: {exc}")

    async def _post(self, service: str, url: str, **kwargs: Any) -> dict[str, Any]:
        """POST to Sarvam, retrying once on a network or 5xx error. Raises ProviderError."""
        if not self.settings.sarvam_configured:
            raise ProviderError(service, "SARVAM_API_KEY is not set")
        headers = {"api-subscription-key": self.settings.sarvam_api_key}
        for attempt in range(2):
            try:
                resp = await self._get_async_client().post(url, headers=headers, **kwargs)
                resp.raise_for_status()
                return resp.json()
            except (httpx.HTTPError, ValueError) as exc:
                if attempt == 0 and self._is_retryable_http_error(exc):
                    continue
                raise self._error(service, exc) from exc
        raise AssertionError("unreachable")

    async def async_transcribe_pcm(
        self,
        pcm_bytes: bytes,
        sample_rate: int = 8000,
        language_code: str = "ta-IN",
    ) -> STTResult:
        """Speech to text via Sarvam Saaras."""
        t0 = time.perf_counter()
        data = await self._post(
            "sarvam_stt",
            self.STT_URL,
            data=self.build_stt_form_fields(language_code),
            files={"file": ("audio.wav", wrap_pcm_as_wav(pcm_bytes, sample_rate), "audio/wav")},
        )
        return STTResult(
            transcript=str(data.get("transcript", "")).strip(),
            language_code=str(data.get("language_code") or language_code),
            provider=f"sarvam_{self.settings.sarvam_stt_model}",
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    async def async_synthesize_pcm(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        language_code: str = "ta-IN",
        sample_rate: int = 8000,
    ) -> TTSOutput:
        """Text to speech via Sarvam Bulbul."""
        t0 = time.perf_counter()
        data = await self._post(
            "sarvam_tts",
            self.TTS_URL,
            json=self.build_tts_payload(text, adaptation, language_code, sample_rate),
        )
        try:
            pcm = extract_pcm_from_wav(base64.b64decode(data["audios"][0]), sample_rate)
        except (KeyError, IndexError, ValueError, wave.Error) as exc:
            raise ProviderError("sarvam_tts", f"unreadable audio response: {exc}") from exc
        return TTSOutput(
            pcm_bytes=pcm,
            sample_rate=sample_rate,
            provider="sarvam_bulbul",
            pace=adaptation.pace,
            tone=adaptation.tone,
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )

    async def async_chat_completion(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 300,
        temperature: float = 0.6,
        json_mode: bool = False,
    ) -> str:
        """Sarvam chat completion. Without json_mode, follow-up turns that ask for JSON come back empty."""
        data = await self._post(
            "sarvam_llm",
            self.CHAT_URL,
            json={
                "model": self.settings.sarvam_llm_model,
                "messages": messages,
                "max_tokens": max_tokens,
                "temperature": temperature,
                **({"response_format": {"type": "json_object"}} if json_mode else {}),
            },
        )
        try:
            content = (data["choices"][0]["message"].get("content") or "").strip()
        except (KeyError, IndexError, AttributeError) as exc:
            raise ProviderError("sarvam_llm", f"unexpected response shape: {exc}") from exc
        if not content:
            raise ProviderError("sarvam_llm", "empty reply")
        return content
