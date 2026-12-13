"""Phase 2 Speech-to-Speech Adapter: AWS Bedrock Amazon Nova 2 Sonic (Section 7.2)."""

from __future__ import annotations

import base64
import importlib.util
import json
import uuid
from dataclasses import dataclass
from typing import Any

from app.adapters.audio_utils import resample_pcm16
from app.config import Settings
from app.models import EmotionState, VoiceAdaptation
from app.triage.prompts.emergency_prompt import build_emergency_system_prompt


@dataclass
class NovaSonicSessionConfig:
    model_id: str
    region: str
    input_sample_rate: int = 16000
    output_sample_rate: int = 24000
    voice_id: str = "kiara"  # Indian English / Hindi polyglot voice
    system_prompt: str = ""
    pace: float = 1.0


class AWSNovaSonicAdapter:
    """Prepares Nova 2 Sonic bidirectional streaming events & 8kHz<->16kHz/24kHz PCM conversion."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def is_duplex_sdk_available() -> bool:
        """Return True if aws_sdk_bedrock_runtime (HTTP/2 CRT bidirectional stream SDK) is installed."""
        return importlib.util.find_spec("aws_sdk_bedrock_runtime") is not None

    def build_session_config(
        self,
        language: str,
        emotion_state: EmotionState,
        adaptation: VoiceAdaptation,
    ) -> NovaSonicSessionConfig:
        system_prompt = build_emergency_system_prompt(language, emotion_state)
        return NovaSonicSessionConfig(
            model_id=self.settings.bedrock_sonic_model_id,
            region=self.settings.aws_region,
            system_prompt=system_prompt,
            pace=adaptation.pace,
        )

    @staticmethod
    def ingress_to_sonic_pcm(pcm_bytes: bytes, exotel_sample_rate: int = 8000) -> bytes:
        """Upsample 8kHz Exotel PCM to 16kHz PCM expected by Amazon Nova 2 Sonic."""
        return resample_pcm16(pcm_bytes, exotel_sample_rate, 16000)

    @staticmethod
    def sonic_to_egress_pcm(pcm_bytes: bytes, exotel_sample_rate: int = 8000) -> bytes:
        """Downsample 24kHz Nova 2 Sonic output PCM to Exotel 8kHz/16kHz PCM."""
        return resample_pcm16(pcm_bytes, 24000, exotel_sample_rate)

    @staticmethod
    def build_session_start_event(max_tokens: int = 512, temperature: float = 0.3) -> dict[str, Any]:
        return {
            "event": {
                "sessionStart": {
                    "inferenceConfiguration": {
                        "maxTokens": max_tokens,
                        "topP": 0.9,
                        "temperature": temperature,
                    }
                }
            }
        }

    @staticmethod
    def build_prompt_start_event(
        prompt_name: str,
        voice_id: str = "kiara",
        output_sample_rate: int = 24000,
    ) -> dict[str, Any]:
        return {
            "event": {
                "promptStart": {
                    "promptName": prompt_name,
                    "textOutputConfiguration": {"mediaType": "text/plain"},
                    "audioOutputConfiguration": {
                        "mediaType": "audio/lpcm",
                        "sampleRateHertz": output_sample_rate,
                        "sampleSizeBits": 16,
                        "channelCount": 1,
                        "voiceId": voice_id,
                        "encoding": "base64",
                        "audioType": "SPEECH",
                    },
                }
            }
        }

    @staticmethod
    def build_audio_input_event(prompt_name: str, content_name: str, pcm_16k: bytes) -> dict[str, Any]:
        return {
            "event": {
                "audioInput": {
                    "promptName": prompt_name,
                    "contentName": content_name,
                    "content": base64.b64encode(pcm_16k).decode("ascii"),
                }
            }
        }

    async def open_duplex_session(
        self,
        language: str,
        emotion_state: EmotionState,
        adaptation: VoiceAdaptation,
    ) -> "NovaSonicDuplexSession":
        """Open a live InvokeModelWithBidirectionalStream session if SDK & AWS creds are present."""
        if not self.settings.aws_configured:
            raise RuntimeError("AWS credentials not configured")
        if not self.is_duplex_sdk_available():
            raise RuntimeError(
                "aws-sdk-bedrock-runtime[awscrt] is not installed; use Polly + Nova Converse fallback."
            )
        cfg = self.build_session_config(language, emotion_state, adaptation)
        session = NovaSonicDuplexSession(cfg, self.settings)
        await session.connect()
        return session


class NovaSonicDuplexSession:
    """Thin async wrapper around InvokeModelWithBidirectionalStream for Nova 2 Sonic."""

    def __init__(self, config: NovaSonicSessionConfig, settings: Settings) -> None:
        self.config = config
        self.settings = settings
        self.prompt_name = f"prompt-{uuid.uuid4().hex[:8]}"
        self.audio_content_name = f"audio-{uuid.uuid4().hex[:8]}"
        self._stream: Any = None

    async def connect(self) -> None:
        from aws_sdk_bedrock_runtime import AsyncBedrockRuntimeClient, AsyncBedrockRuntimeConfig
        from aws_sdk_bedrock_runtime.models import InvokeModelWithBidirectionalStreamOperationInput
        from smithy_http.aio.crt import AWSCRTHTTPClient

        sdk_cfg = await AsyncBedrockRuntimeConfig.resolve(
            region=self.config.region,
            transport=AWSCRTHTTPClient(),
        )
        client = AsyncBedrockRuntimeClient(config=sdk_cfg)
        self._stream = await client.invoke_model_with_bidirectional_stream(
            InvokeModelWithBidirectionalStreamOperationInput(model_id=self.config.model_id)
        ).__aenter__()

        await self._send_json(AWSNovaSonicAdapter.build_session_start_event())
        await self._send_json(
            AWSNovaSonicAdapter.build_prompt_start_event(
                prompt_name=self.prompt_name,
                voice_id=self.config.voice_id,
                output_sample_rate=self.config.output_sample_rate,
            )
        )

    async def _send_json(self, payload: dict[str, Any]) -> None:
        from aws_sdk_bedrock_runtime.models import (
            BidirectionalInputPayloadPart,
            InvokeModelWithBidirectionalStreamInputChunk,
        )

        raw = json.dumps(payload).encode("utf-8")
        chunk = InvokeModelWithBidirectionalStreamInputChunk(bytes=raw)
        await self._stream.send(BidirectionalInputPayloadPart(chunk=chunk))

    async def send_audio(self, pcm_bytes: bytes, exotel_sample_rate: int = 8000) -> None:
        if self._stream is None:
            raise RuntimeError("NovaSonicDuplexSession is not connected")
        pcm_16k = AWSNovaSonicAdapter.ingress_to_sonic_pcm(pcm_bytes, exotel_sample_rate)
        await self._send_json(
            AWSNovaSonicAdapter.build_audio_input_event(
                self.prompt_name,
                self.audio_content_name,
                pcm_16k,
            )
        )

    async def close(self) -> None:
        if self._stream is not None:
            await self._stream.close()
            self._stream = None
