"""PCM16 audio utilities: resampling, 320-byte Exotel framing, VAD barge-in, and test audio synthesis."""

from __future__ import annotations

import array
import math
import random
import sys


def pcm16_from_floats(samples: list[float]) -> bytes:
    """Encode normalized [-1.0, 1.0] floats to signed 16-bit little-endian PCM bytes."""
    clipped = [max(-32768, min(32767, int(s * 32767.0))) for s in samples]
    arr = array.array("h", clipped)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def resample_pcm16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Linear-interpolation resampler for 16-bit mono PCM (e.g., 8kHz <-> 16kHz <-> 24kHz)."""
    if src_rate == dst_rate or not pcm_bytes:
        return pcm_bytes

    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len <= 0:
        return b""

    src = array.array("h")
    src.frombytes(pcm_bytes[:usable_len])
    if sys.byteorder != "little":
        src.byteswap()

    n_src = len(src)
    if n_src < 2:
        return pcm_bytes

    n_dst = max(1, int(round(n_src * (dst_rate / src_rate))))
    ratio = (n_src - 1) / max(1, n_dst - 1) if n_dst > 1 else 0.0
    dst = array.array("h")
    for i in range(n_dst):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = src[idx]
        s1 = src[min(idx + 1, n_src - 1)]
        dst.append(int(s0 + (s1 - s0) * frac))

    if sys.byteorder != "little":
        dst.byteswap()
    return dst.tobytes()


def chunk_pcm_320(pcm_bytes: bytes, chunk_size: int = 3200) -> list[bytes]:
    """Split PCM audio into chunks sized in multiples of 320 bytes (Exotel requirement)."""
    if chunk_size % 320 != 0:
        raise ValueError("chunk_size must be a multiple of 320 bytes")
    if not pcm_bytes:
        return []
    chunks: list[bytes] = []
    for offset in range(0, len(pcm_bytes), chunk_size):
        piece = pcm_bytes[offset : offset + chunk_size]
        rem = len(piece) % 320
        if rem != 0:
            piece = piece + b"\x00" * (320 - rem)
        chunks.append(piece)
    return chunks


class SimpleVAD:
    """Low-latency Voice Activity Detector for Exotel barge-in detection."""

    def __init__(
        self,
        rms_threshold: float = 0.035,
        consecutive_speech_frames: int = 2,
        subframe_samples: int = 160,
    ) -> None:
        self.rms_threshold = rms_threshold
        self.consecutive_speech_frames = consecutive_speech_frames
        self.subframe_samples = subframe_samples
        self._streak = 0

    def is_speech(self, pcm_bytes: bytes) -> bool:
        usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if usable < 32:
            return False
        samples = array.array("h")
        samples.frombytes(pcm_bytes[:usable])
        if sys.byteorder != "little":
            samples.byteswap()

        step = max(32, self.subframe_samples)
        triggered = False
        for start in range(0, len(samples), step):
            chunk = samples[start : start + step]
            if len(chunk) < 16:
                continue
            mean_sq = sum((s / 32768.0) ** 2 for s in chunk) / len(chunk)
            rms = math.sqrt(mean_sq)
            if rms >= self.rms_threshold:
                self._streak += 1
                if self._streak >= self.consecutive_speech_frames:
                    triggered = True
            else:
                self._streak = 0
        return triggered

    def reset(self) -> None:
        self._streak = 0


def synthesize_test_audio(
    profile: str = "calm",
    duration_s: float = 1.8,
    sample_rate: int = 8000,
) -> bytes:
    """Generate realistic synthetic PCM16 audio frames for testing acoustic emotion detection.

    Profiles:
      - calm: steady ~140 Hz fundamental, moderate RMS (~0.09), normal pauses
      - anxious: faster syllable bursts, raised pitch (~215 Hz), higher RMS (~0.20)
      - panic: shouting spikes (~0.58 peak RMS), erratic high pitch (290-390 Hz), high ZCR
      - silent: near-zero ambient noise floor (<0.004 RMS)
    """
    n_samples = int(duration_s * sample_rate)
    rng = random.Random(42)
    samples: list[float] = []

    for i in range(n_samples):
        t = i / sample_rate
        if profile == "silent":
            samples.append(rng.uniform(-0.003, 0.003))
        elif profile == "calm":
            # Smooth 140 Hz voice with gentle 3 Hz syllable envelope
            env = 0.55 + 0.45 * math.sin(2 * math.pi * 3.0 * t)
            val = 0.11 * env * (
                0.75 * math.sin(2 * math.pi * 140.0 * t)
                + 0.25 * math.sin(2 * math.pi * 280.0 * t)
            )
            samples.append(val + rng.uniform(-0.005, 0.005))
        elif profile == "anxious":
            # Faster 5.5 Hz speech bursts, raised ~220 Hz pitch
            env = max(0.0, math.sin(2 * math.pi * 5.5 * t))
            f0 = 220.0 + 22.0 * math.sin(2 * math.pi * 2.5 * t)
            val = 0.26 * env * (
                0.7 * math.sin(2 * math.pi * f0 * t)
                + 0.3 * math.sin(2 * math.pi * (2 * f0) * t)
            )
            samples.append(val + rng.uniform(-0.012, 0.012))
        elif profile == "panic":
            # Screaming / crying: high RMS spikes, large F0 variance (300-410 Hz), harsh harmonics
            burst = 1.0 if math.sin(2 * math.pi * 6.5 * t) > -0.35 else 0.15
            f0 = 335.0 + 65.0 * math.sin(2 * math.pi * 4.2 * t)
            val = 0.58 * burst * (
                0.55 * math.sin(2 * math.pi * f0 * t)
                + 0.30 * math.sin(2 * math.pi * (2 * f0) * t)
                + 0.15 * math.sin(2 * math.pi * (3 * f0) * t)
            )
            samples.append(max(-0.98, min(0.98, val + rng.uniform(-0.06, 0.06))))
        else:
            raise ValueError(f"Unknown audio profile: {profile}")

    return pcm16_from_floats(samples)
