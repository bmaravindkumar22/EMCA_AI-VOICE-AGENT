"""Acoustic feature extraction over 1.5-2.0s PCM16 audio windows (8kHz / 16kHz)."""

from __future__ import annotations

import array
import math
import statistics
import sys

from app.models import AcousticMetrics


def pcm16_to_floats(pcm_bytes: bytes) -> list[float]:
    """Decode signed 16-bit little-endian PCM bytes into normalized [-1.0, 1.0] floats."""
    usable_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable_len <= 0:
        return []
    samples = array.array("h")
    samples.frombytes(pcm_bytes[:usable_len])
    if sys.byteorder != "little":
        samples.byteswap()
    return [s / 32768.0 for s in samples]


def _estimate_f0_autocorr(frame: list[float], sample_rate: int) -> float | None:
    """Estimate fundamental frequency (F0 in Hz) using normalized autocorrelation."""
    n = len(frame)
    if n < 64:
        return None
    energy = sum(x * x for x in frame)
    if energy < 1e-5:
        return None

    min_lag = max(1, int(sample_rate / 500))  # 500 Hz max (scream/crying pitch)
    max_lag = min(n - 1, int(sample_rate / 75))  # 75 Hz min
    if max_lag <= min_lag:
        return None

    best_corr = 0.0
    best_lag = 0
    for lag in range(min_lag, max_lag + 1):
        num = 0.0
        den_a = 0.0
        den_b = 0.0
        limit = n - lag
        for i in range(limit):
            a = frame[i]
            b = frame[i + lag]
            num += a * b
            den_a += a * a
            den_b += b * b
        denom = math.sqrt(den_a * den_b)
        if denom > 1e-9:
            corr = num / denom
            if corr > best_corr:
                best_corr = corr
                best_lag = lag

    # Require reasonable periodicity to treat frame as voiced
    if best_corr >= 0.42 and best_lag > 0:
        return sample_rate / best_lag
    return None


def analyze_acoustic_window(
    pcm_bytes: bytes,
    sample_rate: int = 8000,
    transcript_word_count: int | None = None,
    trailing_silence_s: float = 0.0,
) -> AcousticMetrics:
    """Extract RMS spikes, ZCR, Pitch Variance (F0), Speech Rate (WPM), and Pause metrics."""
    samples = pcm16_to_floats(pcm_bytes)
    if not samples:
        return AcousticMetrics(silence_duration_s=trailing_silence_s, pause_ratio=1.0)

    frame_size = max(160, int(sample_rate * 0.025))  # 25ms frame
    hop_size = max(80, int(sample_rate * 0.020))     # 20ms hop
    window_duration_s = len(samples) / sample_rate

    frame_rms: list[float] = []
    frame_zcr: list[float] = []
    voiced_f0: list[float] = []
    active_frames = 0
    silence_threshold = 0.015

    # Subsample pitch estimation every 2nd frame for low CPU overhead
    frame_idx = 0
    for start in range(0, max(1, len(samples) - frame_size + 1), hop_size):
        frame = samples[start : start + frame_size]
        if not frame:
            continue
        rms = math.sqrt(sum(x * x for x in frame) / len(frame))
        frame_rms.append(rms)

        crossings = 0
        prev = frame[0]
        for cur in frame[1:]:
            if (prev >= 0.0 > cur) or (prev < 0.0 <= cur):
                crossings += 1
            prev = cur
        zcr = crossings / max(1, len(frame) - 1)
        frame_zcr.append(zcr)

        if rms >= silence_threshold:
            active_frames += 1
            if frame_idx % 2 == 0:
                f0 = _estimate_f0_autocorr(frame, sample_rate)
                if f0 is not None:
                    voiced_f0.append(f0)
        frame_idx += 1

    if not frame_rms:
        return AcousticMetrics(silence_duration_s=trailing_silence_s, pause_ratio=1.0)

    rms_mean = statistics.fmean(frame_rms)
    peak_rms = max(frame_rms)
    spike_frames = sum(1 for r in frame_rms if r > max(0.18, rms_mean * 1.8))
    volume_spike_ratio = spike_frames / len(frame_rms)

    zcr_mean = statistics.fmean(frame_zcr)
    zcr_variance = statistics.pvariance(frame_zcr) if len(frame_zcr) > 1 else 0.0

    f0_mean_hz = statistics.fmean(voiced_f0) if voiced_f0 else 0.0
    f0_std_hz = statistics.pstdev(voiced_f0) if len(voiced_f0) > 1 else 0.0

    voiced_ratio = active_frames / len(frame_rms)
    pause_ratio = 1.0 - voiced_ratio

    # Measure trailing continuous silence within the window if caller didn't supply external silence
    consec_silent = 0
    for r in reversed(frame_rms):
        if r < silence_threshold:
            consec_silent += 1
        else:
            break
    internal_trailing_silence_s = consec_silent * (hop_size / sample_rate)
    silence_duration_s = max(trailing_silence_s, internal_trailing_silence_s)

    # Speech rate (WPM): estimate syllable bursts from acoustic RMS envelope
    # Clamp minimum denominator to 1.2s so short <1s fragments don't spike WPM artificially
    bursts = 0
    in_burst = False
    burst_thresh = max(0.025, rms_mean * 0.9)
    for r in frame_rms:
        if r >= burst_thresh and not in_burst:
            bursts += 1
            in_burst = True
        elif r < burst_thresh * 0.6:
            in_burst = False
    estimated_words = bursts / 1.8
    if transcript_word_count is not None and window_duration_s >= 3.5:
        estimated_wpm = (transcript_word_count / window_duration_s) * 60.0
    elif bursts >= 3 and voiced_ratio >= 0.30:
        estimated_wpm = (estimated_words / max(1.2, window_duration_s)) * 60.0
    else:
        estimated_wpm = (estimated_words / max(1.5, window_duration_s)) * 60.0

    # Combine normalized acoustic distress indicators [0.0, 1.0]
    # Calibrated for both 8kHz telephony and AGC-compressed browser microphones
    crest_factor = peak_rms / max(0.015, rms_mean)
    crest_score = min(1.0, max(0.0, (crest_factor - 2.6) / 2.2))
    energy_score = (
        min(1.0, max(0.0, (peak_rms - 0.11) / 0.38)) * 0.48
        + min(1.0, volume_spike_ratio * 2.5) * 0.32
        + crest_score * 0.20
    )
    pitch_score = 0.0
    if f0_mean_hz > 0:
        elevated_f0 = min(1.0, max(0.0, (f0_mean_hz - 175.0) / 165.0))
        jitter_f0 = min(1.0, max(0.0, (f0_std_hz - 20.0) / 60.0))
        pitch_score = 0.50 * elevated_f0 + 0.50 * jitter_f0

    zcr_score = min(1.0, max(0.0, (zcr_mean - 0.11) / 0.24))
    rate_score = min(1.0, max(0.0, (estimated_wpm - 140.0) / 85.0))

    acoustic_distress_score = min(
        1.0,
        0.34 * energy_score + 0.34 * pitch_score + 0.14 * zcr_score + 0.18 * rate_score,
    )

    return AcousticMetrics(
        rms_energy=round(rms_mean, 4),
        peak_rms=round(peak_rms, 4),
        volume_spike_ratio=round(volume_spike_ratio, 4),
        zcr_mean=round(zcr_mean, 4),
        zcr_variance=round(zcr_variance, 6),
        f0_mean_hz=round(f0_mean_hz, 2),
        f0_std_hz=round(f0_std_hz, 2),
        estimated_wpm=round(estimated_wpm, 1),
        pause_ratio=round(pause_ratio, 4),
        silence_duration_s=round(silence_duration_s, 2),
        voiced_ratio=round(voiced_ratio, 4),
        acoustic_distress_score=round(acoustic_distress_score, 4),
    )
