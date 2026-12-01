import math
from types import SimpleNamespace

import numpy as np
import pytest
from engagelab_pipeline.sources.rppg import WebcamPulse, estimate_pulse


def test_pos_estimates_pulse_from_irregular_frame_times():
    times = np.linspace(0, 12, 301)
    times[1:-1] += 0.007 * np.sin(np.arange(1, len(times) - 1))
    pulse = np.sin(2 * np.pi * 1.3 * times)
    brightness = 1 + 0.08 * np.sin(2 * np.pi * 0.3 * times)
    rgb = brightness[:, None] * (
        np.array([140, 110, 90]) + pulse[:, None] * np.array([0.3, 1.1, 0.15])
    )
    estimate, quality = estimate_pulse(times, rgb)
    assert estimate == pytest.approx(78, abs=1.5)
    assert quality > 0.8
    valid = (times < 4) | (times > 5)
    assert math.isnan(estimate_pulse(times[valid], rgb[valid])[0])
    assert math.isnan(estimate_pulse(times, np.ones_like(rgb) * 127)[0])


def test_webcam_pulse_waits_for_a_window_and_drops_estimate_after_losing_face():
    samples = []
    outlet = SimpleNamespace(
        push_sample=lambda values, timestamp: samples.append((timestamp, values))
    )
    tracker = WebcamPulse(outlet)
    face = (0.0, 0.0, 1.0, 1.0)
    for index in range(261):
        stamp = index / 20
        pulse = math.sin(2 * math.pi * 1.2 * stamp)
        pixel = np.array([90 + pulse, 110 + 4 * pulse, 140 + pulse], dtype=np.uint8)
        frame = np.broadcast_to(pixel, (16, 16, 3))
        tracker.observe(frame, stamp, face if stamp < 13 else None)

    assert samples[0][0] == 0
    assert all(math.isnan(values[0]) for stamp, values in samples if stamp < 12)
    assert samples[-2][0] == 12
    assert samples[-2][1][0] == pytest.approx(72, abs=1.5)
    assert samples[-1][0] == 13
    assert math.isnan(samples[-1][1][0])
    assert samples[-1][1][1] == 0
