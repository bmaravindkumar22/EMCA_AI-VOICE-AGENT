"""Phase 2 Fallback Adapter: Amazon Polly SSML emotion-paced TTS & Amazon Transcribe config (Section 7.2)."""

from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

from app.adapters.audio_utils import resample_pcm16
from app.config import Settings
from app.models import VoiceAdaptation

logger = logging.getLogger(__name__)


class AWSTranscribePollyAdapter:
    """Formats deterministic SSML prosody for Amazon Polly based on dynamic EmotionState."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._polly_client: Any = None
        self._access_denied: bool = False

    def _get_polly_client(self) -> Any:
        if self._polly_client is None:
            import boto3

            kwargs: dict[str, Any] = {"region_name": self.settings.aws_region}
            if self.settings.aws_access_key_id and self.settings.aws_secret_access_key:
                kwargs["aws_access_key_id"] = self.settings.aws_access_key_id
                kwargs["aws_secret_access_key"] = self.settings.aws_secret_access_key
            self._polly_client = boto3.client("polly", **kwargs)
        return self._polly_client

    @staticmethod
    def select_voice_id(language_code: str) -> str:
        """Pick an appropriate Indian neural voice supported by Amazon Polly."""
        # Kajal is Amazon Polly's bilingual Indian English / Hindi Neural voice
        if language_code.startswith(("hi", "en")):
            return "Kajal"
        return "Kajal"

    @staticmethod
    def build_polly_ssml(text: str, adaptation: VoiceAdaptation) -> str:
        escaped = html.escape(text)
        volume = "soft" if adaptation.emotion_state.value == "SHOCK_SILENT" else "medium"
        return (
            f"<speak>"
            f'<prosody rate="{adaptation.polly_rate_ssml}" volume="{volume}">'
            f"{escaped}"
            f"</prosody>"
            f"</speak>"
        )

    def synthesize_ssml_pcm(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        voice_id: str | None = None,
        language_code: str = "en-IN",
        sample_rate: int = 8000,
    ) -> bytes:
        """Call Amazon Polly via boto3 if installed and AWS credentials are configured."""
        if not self.settings.aws_configured or self._access_denied or not text.strip():
            return b""
        ssml = self.build_polly_ssml(text, adaptation)
        polly_rate = "16000" if sample_rate >= 16000 else "8000"
        chosen_voice = voice_id or self.select_voice_id(language_code)
        try:
            client = self._get_polly_client()
            resp = client.synthesize_speech(
                Engine="neural",
                VoiceId=chosen_voice,
                LanguageCode="hi-IN" if language_code.startswith("hi") else "en-IN",
                OutputFormat="pcm",
                SampleRate=polly_rate,
                TextType="ssml",
                Text=ssml,
            )
            pcm = resp["AudioStream"].read()
            if int(polly_rate) != sample_rate:
                pcm = resample_pcm16(pcm, int(polly_rate), sample_rate)
            return pcm
        except Exception as exc:
            if "AccessDeniedException" in str(exc):
                self._access_denied = True
            logger.warning("Amazon Polly TTS failed: %s", exc)
            return b""

    async def async_synthesize_ssml_pcm(
        self,
        text: str,
        adaptation: VoiceAdaptation,
        voice_id: str | None = None,
        language_code: str = "en-IN",
        sample_rate: int = 8000,
    ) -> bytes:
        """Non-blocking wrapper around Amazon Polly SSML synthesis."""
        return await asyncio.to_thread(
            self.synthesize_ssml_pcm,
            text,
            adaptation,
            voice_id,
            language_code,
            sample_rate,
        )
