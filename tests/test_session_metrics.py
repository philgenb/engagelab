import numpy as np
from engagelab_pipeline.session_metrics import MAX_POINTS, _plot_points


def test_large_signal_preserves_single_sample_extrema_and_gap():
    times = np.arange(10_000) / 100
    values = np.zeros(len(times))
    values[141] = 20
    values[817] = -14
    values[2000:2500] = np.nan

    points = _plot_points(times, values, 100)
    assert [times[141], 20] in points
    assert [times[817], -14] in points
    assert sum(value is None for _, value in points) == 1
    assert len(points) <= MAX_POINTS + 1
