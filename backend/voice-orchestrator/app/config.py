"""Configuration loader for the Emotion-Assisted Emergency Voice Orchestrator."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.errors import ConfigError


def _load_dotenv(dotenv_path: Path) -> None:
    """Populate os.environ from a local .env file without overriding existing vars."""
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _turn_sensitivity(value: str) -> str:
    level = value.strip().upper()
    if level not in {"HIGH", "MEDIUM", "LOW"}:
        raise ConfigError(f"TURN_SENSITIVITY must be HIGH, MEDIUM or LOW, not {value!r}")
    return level


@dataclass(frozen=True)
class Settings:
    """Runtime settings for telephony, STT/TTS, LLMs, and emotion analysis."""

    # Exotel Telephony & SMS
    exotel_account_sid: str = ""
    exotel_api_key: str = ""
    exotel_api_token: str = ""
    exotel_subdomain: str = "api.in.exotel.com"
    exotel_caller_id: str = ""
    exotel_sms_sender_id: str = "HOSPEM"
    exotel_dlt_entity_id: str = ""
    exotel_dlt_template_id: str = ""
    # Off until DLT registration is done: the agent then locates callers from the place they name.
    location_sms_enabled: bool = True

    # Phase 1: Sarvam AI (Tamil / Tanglish)
    sarvam_api_key: str = ""
    sarvam_stt_model: str = "saaras:v4"
    sarvam_stt_mode: str = "codemix"
    sarvam_tts_model: str = "bulbul:v3"
    sarvam_tts_speaker: str = "priya"
    sarvam_llm_model: str = "sarvam-105b-conversations"

    # Phase 2: AWS Bedrock / Transcribe / Polly
    aws_region: str = "us-east-1"
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    bedrock_sonic_model_id: str = "amazon.nova-2-sonic-v1:0"
    bedrock_llm_model_id: str = "amazon.nova-pro-v1:0"
    s3_recordings_bucket: str = ""

    # Orchestrator parameters
    public_base_url: str = ""
    auth_secret: str = ""
    service_key: str = ""
    exotel_stream_user: str = ""
    exotel_stream_password: str = ""
    alert_webhook_url: str = ""
    dispatch_api_url: str = ""
    default_language: str = "ta-IN"
    turn_sensitivity: str = "MEDIUM"  # HIGH, MEDIUM or LOW
    sample_rate: int = 8000
    emotion_window_seconds: float = 1.6
    shock_silence_threshold_seconds: float = 3.5
    hospital_fallback_phone: str = "+914422220108"

    @property
    def exotel_sms_configured(self) -> bool:
        return bool(self.exotel_account_sid and self.exotel_api_key and self.exotel_api_token)

    @property
    def sarvam_configured(self) -> bool:
        return bool(self.sarvam_api_key)

    @property
    def aws_configured(self) -> bool:
        return bool(self.aws_access_key_id and self.aws_secret_access_key)

    @property
    def dispatch_api_configured(self) -> bool:
        return bool(self.dispatch_api_url.strip())

    def require_runtime(self) -> None:
        """Refuse to start when a service the live call flow depends on is not configured."""
        required = {
            "SARVAM_API_KEY": self.sarvam_api_key,
            "EXOTEL_ACCOUNT_SID": self.exotel_account_sid,
            "EXOTEL_API_KEY": self.exotel_api_key,
            "EXOTEL_API_TOKEN": self.exotel_api_token,
            "AWS_ACCESS_KEY_ID": self.aws_access_key_id,
            "AWS_SECRET_ACCESS_KEY": self.aws_secret_access_key,
            "PUBLIC_BASE_URL": self.public_base_url,
            "DISPATCH_API_URL": self.dispatch_api_url,
            "EXOTEL_STREAM_USER": self.exotel_stream_user,
            "EXOTEL_STREAM_PASSWORD": self.exotel_stream_password,
        }
        missing = [name for name, value in required.items() if not value.strip()]
        missing += [
            f"{name} (32 characters or more)"
            for name, value in (("AUTH_SECRET", self.auth_secret), ("SERVICE_KEY", self.service_key))
            if len(value) < 32
        ]
        if missing:
            raise ConfigError(f"Missing required settings in .env: {', '.join(missing)}")

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "Settings":
        if env_path is None:
            # Walk up from this file to find .env if present
            for candidate in [
                Path.cwd() / ".env",
                *(folder / ".env" for folder in Path(__file__).resolve().parents[2:4]),
            ]:
                if candidate.exists():
                    env_path = candidate
                    break
        if env_path is not None:
            _load_dotenv(env_path)

        return cls(
            exotel_account_sid=os.getenv("EXOTEL_ACCOUNT_SID", ""),
            exotel_api_key=os.getenv("EXOTEL_API_KEY", ""),
            exotel_api_token=os.getenv("EXOTEL_API_TOKEN", ""),
            exotel_subdomain=os.getenv("EXOTEL_SUBDOMAIN", "api.in.exotel.com"),
            exotel_caller_id=os.getenv("EXOTEL_CALLER_ID", ""),
            exotel_sms_sender_id=os.getenv("EXOTEL_SMS_SENDER_ID", "HOSPEM"),
            exotel_dlt_entity_id=os.getenv("EXOTEL_DLT_ENTITY_ID", ""),
            exotel_dlt_template_id=os.getenv("EXOTEL_DLT_TEMPLATE_ID", ""),
            location_sms_enabled=os.getenv("LOCATION_SMS_ENABLED", "true").lower() != "false",
            sarvam_api_key=os.getenv("SARVAM_API_KEY", ""),
            sarvam_stt_model=os.getenv("SARVAM_STT_MODEL", "saaras:v4"),
            sarvam_stt_mode=os.getenv("SARVAM_STT_MODE", "codemix"),
            sarvam_tts_model=os.getenv("SARVAM_TTS_MODEL", "bulbul:v3"),
            sarvam_tts_speaker=os.getenv("SARVAM_TTS_SPEAKER", "priya"),
            sarvam_llm_model=os.getenv("SARVAM_LLM_MODEL", "sarvam-105b-conversations"),
            aws_region=os.getenv("AWS_REGION", "us-east-1"),
            aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", ""),
            aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", ""),
            bedrock_sonic_model_id=os.getenv("BEDROCK_SONIC_MODEL_ID", "amazon.nova-2-sonic-v1:0"),
            bedrock_llm_model_id=os.getenv("BEDROCK_LLM_MODEL_ID", "amazon.nova-pro-v1:0"),
            s3_recordings_bucket=os.getenv("S3_RECORDINGS_BUCKET", ""),
            public_base_url=os.getenv("PUBLIC_BASE_URL", ""),
            auth_secret=os.getenv("AUTH_SECRET", ""),
            service_key=os.getenv("SERVICE_KEY", ""),
            exotel_stream_user=os.getenv("EXOTEL_STREAM_USER", ""),
            exotel_stream_password=os.getenv("EXOTEL_STREAM_PASSWORD", ""),
            alert_webhook_url=os.getenv("ALERT_WEBHOOK_URL", ""),
            dispatch_api_url=os.getenv("DISPATCH_API_URL", ""),
            default_language=os.getenv("VOICE_DEFAULT_LANGUAGE", "ta-IN"),
            turn_sensitivity=_turn_sensitivity(os.getenv("TURN_SENSITIVITY", "MEDIUM")),
            sample_rate=int(os.getenv("VOICE_SAMPLE_RATE", "8000")),
            emotion_window_seconds=float(os.getenv("EMOTION_WINDOW_SECONDS", "1.6")),
            shock_silence_threshold_seconds=float(os.getenv("SHOCK_SILENCE_THRESHOLD_SECONDS", "3.5")),
            hospital_fallback_phone=os.getenv("HOSPITAL_FALLBACK_PHONE", "+914422220108"),
        )
