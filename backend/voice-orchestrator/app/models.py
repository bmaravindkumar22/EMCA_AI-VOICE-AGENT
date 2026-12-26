"""Domain models for emotion detection, emergency triage, and call orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EmotionState(str, Enum):
    """Dynamic Emotion State Machine states (Section 5.2)."""

    CALM_FOCUSED = "CALM_FOCUSED"
    ANXIOUS_URGENT = "ANXIOUS_URGENT"
    HIGH_PANIC = "HIGH_PANIC"
    SHOCK_SILENT = "SHOCK_SILENT"


class TriageSeverity(str, Enum):
    UNKNOWN = "UNKNOWN"
    MODERATE = "MODERATE"
    URGENT = "URGENT"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class VoiceAdaptation:
    """TTS / Nova 2 Sonic voice & conversational adaptation parameters."""

    emotion_state: EmotionState
    pace: float
    pitch_shift: float
    tone: str
    pause_sensitivity: str
    polly_rate_ssml: str
    conversational_strategy: str
    max_sentences: int = 2
    max_words: int = 25


EMOTION_ADAPTATIONS: dict[EmotionState, VoiceAdaptation] = {
    EmotionState.CALM_FOCUSED: VoiceAdaptation(
        emotion_state=EmotionState.CALM_FOCUSED,
        pace=1.0,
        pitch_shift=0.0,
        tone="warm_efficient",
        pause_sensitivity="normal",
        polly_rate_ssml="100%",
        conversational_strategy="They are steady. Be warm and clear, and keep things moving.",
    ),
    EmotionState.ANXIOUS_URGENT: VoiceAdaptation(
        emotion_state=EmotionState.ANXIOUS_URGENT,
        pace=0.97,
        pitch_shift=-0.05,
        tone="reassuring_concise",
        pause_sensitivity="normal",
        polly_rate_ssml="97%",
        conversational_strategy="They are worried. Show you understand the hurry, then give them one thing to do.",
    ),
    EmotionState.HIGH_PANIC: VoiceAdaptation(
        emotion_state=EmotionState.HIGH_PANIC,
        pace=0.93,
        pitch_shift=-0.12,
        tone="calm_lower_register",
        pause_sensitivity="normal",
        polly_rate_ssml="93%",
        conversational_strategy="They are panicking. Steady them first with one short, warm sentence, then one very simple question or step.",
    ),
    EmotionState.SHOCK_SILENT: VoiceAdaptation(
        emotion_state=EmotionState.SHOCK_SILENT,
        pace=0.93,
        pitch_shift=-0.08,
        tone="soft_gentle",
        pause_sensitivity="low",
        polly_rate_ssml="93%",
        conversational_strategy="They have gone quiet. Speak softly, say you are still here, and ask for one tiny thing.",
    ),
}


@dataclass
class AcousticMetrics:
    """Acoustic features extracted over a 1.5-2.0s audio frame window."""

    rms_energy: float = 0.0
    peak_rms: float = 0.0
    volume_spike_ratio: float = 0.0
    zcr_mean: float = 0.0
    zcr_variance: float = 0.0
    f0_mean_hz: float = 0.0
    f0_std_hz: float = 0.0
    estimated_wpm: float = 0.0
    pause_ratio: float = 0.0
    silence_duration_s: float = 0.0
    voiced_ratio: float = 0.0
    acoustic_distress_score: float = 0.0


@dataclass
class LexicalAssessment:
    """Lexical/semantic distress scoring from caller speech text."""

    panic_score: float = 0.0
    urgency_score: float = 0.0
    shock_score: float = 0.0
    matched_phrases: list[str] = field(default_factory=list)
    medical_flags: list[str] = field(default_factory=list)


@dataclass
class EmotionAssessment:
    """Combined dual-signal emotion classifier output."""

    state: EmotionState
    confidence: float
    combined_distress_score: float
    acoustic: AcousticMetrics
    lexical: LexicalAssessment
    adaptation: VoiceAdaptation
    reasons: list[str] = field(default_factory=list)
    timestamp: str = field(default_factory=utc_now_iso)


@dataclass
class AmbulanceAllocation:
    """Allocated ambulance unit returned by allocate_nearest_ambulance."""

    ambulance_id: str
    vehicle_number: str
    ambulance_type: str  # ALS | BLS | ICU
    driver_name: str
    driver_phone: str
    distance_km: float
    eta_minutes: int
    status: str = "DISPATCHED"


@dataclass
class TriageRecord:
    """Live emergency triage record updated continuously during the call."""

    incident_id: str
    exotel_call_sid: str
    caller_phone: str
    language: str = "ta-IN"
    lock_language: bool = False
    emotion_state: EmotionState = EmotionState.CALM_FOCUSED
    emotion_score: float = 0.0

    # SMS & Location
    sms_sent: bool = False
    sms_failures: int = 0
    desk_alerted: bool = False
    sms_disabled: bool = False
    closing: bool = False  # ambulance assigned and announced, the call is being ended
    area_name: str = ""
    landmark_not_found: str = ""
    location_token: str | None = None
    location_url: str | None = None
    location_status: str = "PENDING"  # PENDING | RECEIVED | MANUAL | FAILED
    latitude: float | None = None
    longitude: float | None = None
    location_accuracy_m: float | None = None
    address_text: str | None = None

    # 5 Critical Triage Slots
    consciousness_status: str = "UNKNOWN"   # CONSCIOUS | UNCONSCIOUS | UNKNOWN
    breathing_status: str = "UNKNOWN"       # BREATHING | NOT_BREATHING | LABORED | UNKNOWN
    bleeding_status: str = "UNKNOWN"        # NONE | MODERATE | HEAVY | UNKNOWN
    suspected_injuries: list[str] = field(default_factory=list)
    injury_summary: str = ""
    patient_count: int | None = None
    patient_demographics: str = ""
    hazards: list[str] = field(default_factory=list)
    spoken_landmark: str = ""

    # Severity & Hospital Prep
    triage_severity: TriageSeverity = TriageSeverity.UNKNOWN
    hospital_prep_requirements: list[str] = field(default_factory=list)

    # Dispatch
    assigned_ambulance: AmbulanceAllocation | None = None
    status: str = "CALL_ACTIVE"

    def is_medical_cardiac_or_stroke(self) -> bool:
        return any(i in {"CHEST_PAIN", "CARDIAC_ARREST", "STROKE"} for i in self.suspected_injuries)

    def missing_triage_slots(self) -> list[str]:
        missing: list[str] = []
        if self.consciousness_status == "UNKNOWN":
            missing.append("consciousness")
        if self.breathing_status == "UNKNOWN":
            missing.append("breathing")
        if self.bleeding_status == "UNKNOWN" and not self.suspected_injuries:
            missing.append("bleeding_injury")
        if self.patient_count is None and not self.is_medical_cardiac_or_stroke():
            missing.append("patient_count")
        if not self.hazards and self.status == "CALL_ACTIVE" and not self.is_medical_cardiac_or_stroke():
            missing.append("hazards")
        if self.location_status == "PENDING" and not self.spoken_landmark:
            missing.append("landmark_fallback")
        return missing


@dataclass
class TranscriptEntry:
    """Single conversation turn for live audit & Hospital Dashboard."""

    speaker: str  # CALLER | AGENT | SYSTEM
    language: str
    text_original: str
    text_english: str
    emotion_label: str
    confidence: float
    timestamp: str = field(default_factory=utc_now_iso)


@dataclass
class AgentEvent:
    """Structured real-time event emitted by the Voice Orchestrator."""

    event_type: str
    call_id: str
    payload: dict[str, Any]
    timestamp: str = field(default_factory=utc_now_iso)
