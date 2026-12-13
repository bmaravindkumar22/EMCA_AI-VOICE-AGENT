"""Dual-signal Emotion & Distress Classifier and Dynamic State Machine (Section 5.1 & 5.2)."""

from __future__ import annotations

from app.emotion.acoustic import analyze_acoustic_window
from app.emotion.lexical import analyze_lexical_distress
from app.models import (
    EMOTION_ADAPTATIONS,
    AcousticMetrics,
    EmotionAssessment,
    EmotionState,
    LexicalAssessment,
)


class DistressDetector:
    """Combines 1.5-2.0s acoustic features with lexical distress to drive the Emotion State Machine."""

    def __init__(
        self,
        sample_rate: int = 8000,
        shock_silence_threshold_s: float = 3.5,
    ) -> None:
        self.sample_rate = sample_rate
        self.shock_silence_threshold_s = shock_silence_threshold_s
        self.current_state: EmotionState = EmotionState.CALM_FOCUSED
        self._smoothed_score: float = 0.0
        self._baseline_f0: float | None = None
        self._baseline_rms: float | None = None
        self.history: list[EmotionAssessment] = []

    def assess(
        self,
        pcm_bytes: bytes = b"",
        transcript_text: str = "",
        trailing_silence_s: float = 0.0,
        sample_rate: int | None = None,
    ) -> EmotionAssessment:
        """Analyze audio frame window and/or transcript and update dynamic emotion state."""
        sr = sample_rate or self.sample_rate
        word_count = len(transcript_text.split()) if transcript_text.strip() else None

        has_audio = len(pcm_bytes) >= 320
        if has_audio:
            acoustic = analyze_acoustic_window(
                pcm_bytes=pcm_bytes,
                sample_rate=sr,
                transcript_word_count=word_count,
                trailing_silence_s=trailing_silence_s,
            )
        else:
            acoustic = AcousticMetrics(
                silence_duration_s=trailing_silence_s,
                pause_ratio=1.0 if trailing_silence_s > 0 else 0.0,
            )

        lexical = analyze_lexical_distress(transcript_text)
        reasons: list[str] = []

        # Check SHOCK_SILENT triggers: >3.5s silence or sustained whispering / shock phrases
        audio_duration_s = len(pcm_bytes) / max(1, sr * 2)
        has_meaningful_words = len(transcript_text.strip().split()) >= 1
        is_whispering = (
            has_audio
            and audio_duration_s >= 1.2
            and 0.002 < acoustic.rms_energy < 0.012
            and acoustic.voiced_ratio < 0.18
            and (not has_meaningful_words or lexical.shock_score > 0.0)
        )
        is_long_silence = acoustic.silence_duration_s >= self.shock_silence_threshold_s
        if is_long_silence or is_whispering or lexical.shock_score >= 0.65:
            if is_long_silence:
                reasons.append(f"silence={acoustic.silence_duration_s:.1f}s (>={self.shock_silence_threshold_s}s)")
            if is_whispering:
                reasons.append(f"whispering_rms={acoustic.rms_energy:.4f}")
            if lexical.shock_score >= 0.65:
                reasons.append(f"shock_phrases={lexical.matched_phrases}")

            combined_score = max(0.55, lexical.shock_score, 0.7 if is_long_silence else 0.55)
            new_state = EmotionState.SHOCK_SILENT
            confidence = min(0.96, 0.72 + 0.2 * (1.0 if is_long_silence else lexical.shock_score))
            return self._commit(new_state, confidence, combined_score, acoustic, lexical, reasons)

        # Dual-signal panic & urgency scoring
        lexical_severity = max(lexical.panic_score, lexical.urgency_score * 0.85)
        if has_audio and transcript_text.strip():
            # Let clear lexical panic carry strong weight even if mic AGC flattens volume
            raw_combined = max(
                0.50 * acoustic.acoustic_distress_score + 0.50 * lexical_severity,
                0.85 * lexical_severity if lexical_severity >= 0.50 else 0.0,
            )
        elif has_audio:
            raw_combined = acoustic.acoustic_distress_score
        else:
            raw_combined = lexical_severity

        # Speaker-relative pitch/energy surge (handles AGC-normalized mics & lower-pitched voices)
        if has_audio and acoustic.f0_mean_hz > 0 and acoustic.rms_energy >= 0.015:
            if self._baseline_f0 is None:
                self._baseline_f0 = acoustic.f0_mean_hz
                self._baseline_rms = acoustic.rms_energy
            else:
                if acoustic.f0_mean_hz >= self._baseline_f0 * 1.28:
                    raw_combined = max(raw_combined, 0.42)
                    reasons.append(f"pitch_surge({acoustic.f0_mean_hz:.0f}Hz vs {self._baseline_f0:.0f}Hz)")
                if self._baseline_rms and acoustic.rms_energy >= self._baseline_rms * 1.75:
                    raw_combined = max(raw_combined, 0.40)
                    reasons.append("volume_surge")
                # Slowly adapt baseline when calm
                if raw_combined < 0.30:
                    self._baseline_f0 = 0.85 * self._baseline_f0 + 0.15 * acoustic.f0_mean_hz
                    self._baseline_rms = 0.85 * (self._baseline_rms or acoustic.rms_energy) + 0.15 * acoustic.rms_energy

        # Immediate upward bias for acute screaming or life-threatening lexical triggers
        if acoustic.peak_rms >= 0.42 and acoustic.f0_mean_hz >= 260:
            raw_combined = max(raw_combined, 0.76)
            reasons.append(f"screaming_or_crying(peak_rms={acoustic.peak_rms:.2f}, f0={acoustic.f0_mean_hz:.0f}Hz)")
        if lexical.panic_score >= 0.70:
            raw_combined = max(raw_combined, lexical.panic_score)
            reasons.append(f"panic_phrases={lexical.matched_phrases}")
        elif lexical.urgency_score >= 0.40:
            reasons.append(f"urgency_phrases={lexical.matched_phrases}")

        if acoustic.estimated_wpm >= 155 and has_audio:
            raw_combined = max(raw_combined, 0.45)
            reasons.append(f"fast_speech={acoustic.estimated_wpm:.0f}wpm")
        if acoustic.f0_std_hz >= 45 and has_audio:
            if acoustic.f0_std_hz >= 75 and acoustic.voiced_ratio >= 0.30:
                raw_combined = max(raw_combined, 0.38)
            reasons.append(f"pitch_variance={acoustic.f0_std_hz:.1f}Hz")

        # Exponential smoothing (fast escalation, gradual de-escalation)
        alpha = 0.75 if raw_combined >= self._smoothed_score else 0.45
        self._smoothed_score = alpha * raw_combined + (1.0 - alpha) * self._smoothed_score

        if raw_combined >= 0.65 or self._smoothed_score >= 0.62:
            new_state = EmotionState.HIGH_PANIC
        elif raw_combined >= 0.34 or self._smoothed_score >= 0.34:
            new_state = EmotionState.ANXIOUS_URGENT
        else:
            new_state = EmotionState.CALM_FOCUSED
            if not reasons:
                reasons.append("steady_speech_normal_pitch")

        confidence = min(0.97, 0.62 + 0.35 * max(raw_combined, self._smoothed_score if new_state != EmotionState.CALM_FOCUSED else 0.6))
        return self._commit(new_state, confidence, round(raw_combined, 4), acoustic, lexical, reasons)

    def _commit(
        self,
        state: EmotionState,
        confidence: float,
        combined_score: float,
        acoustic: AcousticMetrics,
        lexical: LexicalAssessment,
        reasons: list[str],
    ) -> EmotionAssessment:
        self.current_state = state
        assessment = EmotionAssessment(
            state=state,
            confidence=round(confidence, 3),
            combined_distress_score=round(combined_score, 4),
            acoustic=acoustic,
            lexical=lexical,
            adaptation=EMOTION_ADAPTATIONS[state],
            reasons=reasons,
        )
        self.history.append(assessment)
        return assessment
