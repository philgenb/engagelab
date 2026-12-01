"""Estimate webcam pulse from changes in facial color over a trailing window."""

import math
from collections import deque

import numpy as np

RPPG_SCHEMA = "engagelab.webcam.rppg.v1"
WINDOW_SECONDS = 12.0
MIN_SAMPLE_RATE = 10.0
MAX_SAMPLE_GAP = 0.35
CHANNELS = (("Webcam pulse", "bpm"), ("rPPG signal quality", "0–1"))


def create_rppg_stream_info(lsl, webcam_info):
    """Describe the pulse estimates and their relationship to camera capture time."""
    webcam_id = webcam_info.source_id()
    info = lsl.StreamInfo(
        "Webcam pulse (rPPG)", "RPPG", len(CHANNELS), 1, "double64", f"{webcam_id}-rppg"
    )
    desc = info.desc()
    for key, value in {
        "schema": RPPG_SCHEMA,
        "webcam_source_id": webcam_id,
        "method": "POS (Wang et al., doi:10.1109/TBME.2016.2609282) and spectral peak",
        "region": "interior of the frontal face rectangle",
        "timestamp_reference": "capture time of the last frame in the trailing window",
        "window_seconds": WINDOW_SECONDS,
        "pulse_range_bpm": "40–180",
        "quality": "fraction of in-band power near the spectral peak; heuristic",
        "missing_values": "NaN pulse during warmup or when signal quality is insufficient",
    }.items():
        desc.append_child_value(key, str(value))
    channels = desc.append_child("channels")
    for label, unit in CHANNELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return info


def estimate_pulse(times: np.ndarray, rgb: np.ndarray) -> tuple[float, float]:
    """Resample irregular frame times and estimate the dominant pulse frequency."""
    rate = (len(times) - 1) / (times[-1] - times[0])
    if rate < MIN_SAMPLE_RATE or np.max(np.diff(times)) > MAX_SAMPLE_GAP:
        return math.nan, 0.0
    uniform = np.linspace(times[-1] - WINDOW_SECONDS, times[-1], round(WINDOW_SECONDS * rate) + 1)
    rate = (len(uniform) - 1) / WINDOW_SECONDS
    rgb = np.column_stack([np.interp(uniform, times, color) for color in rgb.T])

    # POS projects temporally normalized RGB onto two chrominance axes.
    length = round(1.6 * rate)
    pulse = np.zeros(len(uniform))
    weights = np.zeros(len(uniform))
    for start in range(len(uniform) - length + 1):
        segment = slice(start, start + length)
        red, green, blue = (rgb[segment] / rgb[segment].mean(axis=0)).T
        first = green - blue
        second = green + blue - 2 * red
        second_std = second.std()
        if second_std < 1e-8:
            continue
        signal = first + first.std() / second_std * second
        pulse[segment] += signal - signal.mean()
        weights[segment] += 1
    if not weights.any():
        return math.nan, 0.0
    pulse /= np.maximum(1, weights)
    pulse -= pulse.mean()
    if pulse.std() < 1e-4:
        return math.nan, 0.0

    fft_size = 4 * len(pulse)
    power = np.abs(np.fft.rfft(pulse * np.hanning(len(pulse)), n=fft_size)) ** 2
    frequencies = np.fft.rfftfreq(fft_size, d=1 / rate)
    band = (frequencies >= 40 / 60) & (frequencies <= 180 / 60)
    band_power = power[band]
    if band_power.sum() <= 0:
        return math.nan, 0.0
    frequency = frequencies[band][np.argmax(band_power)]
    near_peak = np.abs(frequencies[band] - frequency) <= 1.5 / WINDOW_SECONDS
    quality = float(band_power[near_peak].sum() / band_power.sum())
    return (float(60 * frequency) if quality >= 0.55 else math.nan), quality


class WebcamPulse:
    """Collect facial RGB averages and publish at most one estimate per second."""

    def __init__(self, outlet):
        self.outlet = outlet
        self.samples: deque[tuple[float, np.ndarray]] = deque()
        self.next_output = 0.0

    def reset(self):
        """Discard the last recording's data and start a fresh output cadence."""
        self.samples.clear()
        self.next_output = 0.0

    def observe(self, frame, stamp: float, face: tuple[float, float, float, float] | None):
        """Average interior face colors and timestamp the resulting estimate."""
        if face is None:
            self.samples.clear()
        else:
            x, y, w, h = face
            height, width = frame.shape[:2]
            region = frame[
                round((y + 0.18 * h) * height) : round((y + 0.62 * h) * height),
                round((x + 0.22 * w) * width) : round((x + 0.78 * w) * width),
            ]
            rgb = region[:, :, ::-1].mean(axis=(0, 1)) if region.size else None
            if rgb is None or np.any((rgb < 8) | (rgb > 247)):
                self.samples.clear()
            else:
                if self.samples and stamp - self.samples[-1][0] > MAX_SAMPLE_GAP:
                    self.samples.clear()
                self.samples.append((stamp, rgb))

        cutoff = stamp - WINDOW_SECONDS
        while len(self.samples) > 1 and self.samples[1][0] <= cutoff:
            self.samples.popleft()
        if stamp < self.next_output:
            return
        self.next_output = stamp + 1
        pulse, quality = math.nan, 0.0
        if self.samples and self.samples[0][0] <= cutoff:
            times, colors = zip(*self.samples, strict=True)
            pulse, quality = estimate_pulse(np.asarray(times), np.asarray(colors))
        self.outlet.push_sample([pulse, quality], timestamp=stamp)
