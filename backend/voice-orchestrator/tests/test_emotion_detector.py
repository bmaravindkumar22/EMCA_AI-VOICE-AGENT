"""Tests for Dual-Signal Emotion & Distress Classifier (Section 5.1 & 5.2)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ORCH_DIR = Path(__file__).resolve().parents[1]
if str(_ORCH_DIR) not in sys.path:
    sys.path.insert(0, str(_ORCH_DIR))

from app.adapters.audio_utils import synthesize_test_audio
from app.emotion.acoustic import analyze_acoustic_window
from app.emotion.distress_detector import DistressDetector
from app.emotion.lexical import analyze_lexical_distress
from app.models import EmotionState


class TestEmotionDetector(unittest.TestCase):
    def test_acoustic_panic_vs_calm_features(self) -> None:
        calm_pcm = synthesize_test_audio("calm", duration_s=1.8, sample_rate=8000)
        panic_pcm = synthesize_test_audio("panic", duration_s=1.8, sample_rate=8000)

        calm_m = analyze_acoustic_window(calm_pcm, sample_rate=8000)
        panic_m = analyze_acoustic_window(panic_pcm, sample_rate=8000)

        self.assertGreater(panic_m.peak_rms, calm_m.peak_rms)
        self.assertGreater(panic_m.f0_mean_hz, calm_m.f0_mean_hz)
        self.assertGreater(panic_m.f0_std_hz, calm_m.f0_std_hz)
        self.assertGreater(panic_m.acoustic_distress_score, calm_m.acoustic_distress_score)

    def test_lexical_tamil_and_english_panic_triggers(self) -> None:
        ta = analyze_lexical_distress("ஐயோ ரத்தம் கொட்டுது மூச்சு விடல சீக்கிரம் வாங்க")
        self.assertGreaterEqual(ta.panic_score, 0.93)
        self.assertIn("not_breathing", ta.medical_flags)
        self.assertIn("heavy_bleeding", ta.medical_flags)

        en = analyze_lexical_distress("Please hurry, so much blood, not breathing!")
        self.assertGreaterEqual(en.panic_score, 0.93)
        self.assertIn("not_breathing", en.medical_flags)

    def test_state_machine_transitions_and_adaptations(self) -> None:
        detector = DistressDetector(sample_rate=8000, shock_silence_threshold_s=3.5)

        calm = detector.assess(
            pcm_bytes=synthesize_test_audio("calm", 1.8, 8000),
            transcript_text="There is an accident near the bus stand, one person has a leg injury.",
        )
        self.assertEqual(calm.state, EmotionState.CALM_FOCUSED)
        self.assertEqual(calm.adaptation.pace, 1.0)

        anxious = detector.assess(
            pcm_bytes=synthesize_test_audio("anxious", 1.8, 8000),
            transcript_text="Please hurry, accident happened, ambulance needed fast",
        )
        self.assertIn(anxious.state, {EmotionState.ANXIOUS_URGENT, EmotionState.HIGH_PANIC})
        self.assertLess(anxious.adaptation.pace, 1.0)

        panic = detector.assess(
            pcm_bytes=synthesize_test_audio("panic", 1.8, 8000),
            transcript_text="ஐயோ! ரத்தம் கொட்டுது! சீக்கிரம் வாங்க!",
        )
        self.assertEqual(panic.state, EmotionState.HIGH_PANIC)
        self.assertEqual(panic.adaptation.pace, 0.93)
        self.assertEqual(panic.adaptation.tone, "calm_lower_register")

        shock = detector.assess(
            pcm_bytes=b"",
            transcript_text="",
            trailing_silence_s=4.0,
        )
        self.assertEqual(shock.state, EmotionState.SHOCK_SILENT)
        self.assertEqual(shock.adaptation.pace, 0.93)
        self.assertEqual(shock.adaptation.pause_sensitivity, "low")

    def test_short_quiet_word_not_shock_and_tanglish_panic_detected(self) -> None:
        detector = DistressDetector(sample_rate=16000, shock_silence_threshold_s=3.5)
        short_quiet = synthesize_test_audio("silent", duration_s=0.4, sample_rate=16000)
        res = detector.assess(pcm_bytes=short_quiet, transcript_text="ஆமா.", sample_rate=16000)
        self.assertNotEqual(res.state, EmotionState.SHOCK_SILENT)

        tanglish_panic = detector.assess(
            pcm_bytes=b"",
            transcript_text="mayangitaan ratham poguthu seekiram vanga",
            sample_rate=16000,
        )
        self.assertEqual(tanglish_panic.state, EmotionState.HIGH_PANIC)


if __name__ == "__main__":
    unittest.main()
