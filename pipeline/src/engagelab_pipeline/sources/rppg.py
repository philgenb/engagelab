"""Estimate webcam pulse from changes in facial color over a trailing window."""

import math
from collections import deque

import numpy as np

RPPG_SCHEMA = "engagelab.webcam.rppg.v1"
WINDOW_SECONDS = 12.0
MIN_SAMPLE_RATE = 10.0
MAX_SAMPLE_GAP = 0.35
FACE_REGIONS = (
    (0.32, 0.12, 0.68, 0.26),  # Forehead
    (0.15, 0.43, 0.36, 0.64),  # Left cheek in the image
    (0.64, 0.43, 0.85, 0.64),  # Right cheek in the image
)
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
        "region": "separate forehead and cheek patches inside the frontal face rectangle",
        "timestamp_reference": "capture time of the last frame in the trailing window",
        "window_seconds": WINDOW_SECONDS,
        "pulse_range_bpm": "40–180",
        "quality": "in-band power near peak / total, using median normalized region spectra",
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
    """Estimate the pulse from the shared spectral peak across facial regions."""
    rate = (len(times) - 1) / (times[-1] - times[0])
    if rate < MIN_SAMPLE_RATE or np.max(np.diff(times)) > MAX_SAMPLE_GAP:
        return math.nan, 0.0
    uniform = np.linspace(times[-1] - WINDOW_SECONDS, times[-1], round(WINDOW_SECONDS * rate) + 1)
    rate = (len(uniform) - 1) / WINDOW_SECONDS
    fft_size = 4 * len(uniform)
    frequencies = np.fft.rfftfreq(fft_size, d=1 / rate)
    band = (frequencies >= 40 / 60) & (frequencies <= 180 / 60)
    frequencies = frequencies[band]

    if rgb.ndim == 2:
        rgb = rgb[:, None, :]
    spectra = []
    for region in rgb.transpose(1, 0, 2):
        if not np.isfinite(region).all():
            continue
        colors = np.column_stack([np.interp(uniform, times, color) for color in region.T])
        power = pulse_power(colors, rate, fft_size)[band]
        total = power.sum()
        if total > 0:
            spectra.append(power / total)
    if not spectra:
        return math.nan, 0.0
    band_power = np.median(spectra, axis=0)
    total = band_power.sum()
    if total <= 0:
        return math.nan, 0.0
    frequency = frequencies[np.argmax(band_power)]
    near_peak = np.abs(frequencies - frequency) <= 1.5 / WINDOW_SECONDS
    quality = float(band_power[near_peak].sum() / total)
    return (float(60 * frequency) if quality >= 0.55 else math.nan), quality


def pulse_power(rgb: np.ndarray, rate: float, fft_size: int) -> np.ndarray:
    """Project one region onto the POS chrominance axes and compute its spectrum."""
    length = round(1.6 * rate)
    pulse = np.zeros(len(rgb))
    weights = np.zeros(len(rgb))
    for start in range(len(rgb) - length + 1):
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
    pulse /= np.maximum(1, weights)
    pulse -= pulse.mean()
    if pulse.std() < 1e-4:
        return np.zeros(fft_size // 2 + 1)
    return np.abs(np.fft.rfft(pulse * np.hanning(len(pulse)), n=fft_size)) ** 2


def region_colors(frame, face: tuple[float, float, float, float]) -> np.ndarray:
    """Return RGB means, marking underexposed or saturated regions as missing."""
    x, y, w, h = face
    height, width = frame.shape[:2]
    colors = np.full((len(FACE_REGIONS), 3), np.nan)
    for index, (left, top, right, bottom) in enumerate(FACE_REGIONS):
        patch = frame[
            round((y + top * h) * height) : round((y + bottom * h) * height),
            round((x + left * w) * width) : round((x + right * w) * width),
        ]
        if patch.size:
            rgb = patch[:, :, ::-1].mean(axis=(0, 1))
            if np.all((rgb >= 8) & (rgb <= 247)):
                colors[index] = rgb
    return colors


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
        colors = region_colors(frame, face) if face is not None else None
        if colors is None or not np.isfinite(colors).any():
            self.samples.clear()
        else:
            if self.samples and stamp - self.samples[-1][0] > MAX_SAMPLE_GAP:
                self.samples.clear()
            self.samples.append((stamp, colors))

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
