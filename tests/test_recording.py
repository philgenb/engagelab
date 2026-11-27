from types import SimpleNamespace

import pytest
from engagelab_pipeline.live_stream import WINDOW_BUCKETS, LiveStream
from engagelab_pipeline.recorder import Recorder, RecordingConflict, Source
from engagelab_pipeline.storage import SessionStore


def test_live_monitor_respects_clock_offsets_and_session_boundaries(tmp_path):
    recorder = Recorder(SessionStore(tmp_path))
    recorder._session = {"started_lsl": 100.0}
    recorder._stop_at = 103.0
    recorder._lsl = SimpleNamespace(local_clock=lambda: 110.0)
    inlet = SimpleNamespace(pull_chunk=lambda **_: ([[1], [float("nan")], [3]], [94, 96, 99]))
    source = Source(inlet, {"sample_count": 0}, 5.0, 115.0)

    assert recorder._collect(source) == 3
    assert source.metadata["sample_count"] == 1
    assert source.metadata["last_sample_local"] == 101


@pytest.mark.parametrize(("rate", "late_status"), [(0, "idle"), (1, "stalled")])
def test_live_monitor_keeps_a_bounded_json_safe_history(rate, late_status):
    class Channel:
        def child(self, _):
            return self

        def child_value(self, field):
            return {"label": "Heart rate", "unit": "bpm"}.get(field, "")

        def next_sibling(self, _):
            return self

    info = SimpleNamespace(
        desc=Channel, nominal_srate=lambda: rate, channel_format=lambda: 1, channel_count=lambda: 1
    )
    live = LiveStream(info, video=False, string_format=3)
    assert live.snapshot(1, 0)["status"] == "waiting"
    for tick in range(80):
        live.observe([[72]], tick / 4)
    live.observe([[float("nan")]], 20)

    snapshot = live.snapshot(20, 0)
    assert snapshot["status"] == "receiving"
    [lane] = snapshot["lanes"]
    assert (lane["label"], lane["unit"], lane["value"]) == ("Heart rate", "bpm", None)
    assert lane["points"] == [72] * (WINDOW_BUCKETS - 1) + [None]
    assert len(live.buckets) == WINDOW_BUCKETS
    late = live.snapshot(35, 0)
    assert late["status"] == late_status
    assert late["lanes"][0]["points"] == [None] * WINDOW_BUCKETS


def test_sessions_are_isolated_and_cannot_escape_data_directory(tmp_path):
    store = SessionStore(tmp_path)
    first = store.create("Pilot 01", "Portal 2")
    second = store.create("Pilot 02")
    assert first["id"] != second["id"]
    assert store.get(first["id"])["game"] == "Portal 2"
    assert len(store.list()) == 2
    with pytest.raises(ValueError):
        store.directory("../../outside")
    with pytest.raises(ValueError):
        store.create("   ")


def test_duplicate_streams_and_restarting_completed_sessions_are_rejected(tmp_path):
    store = SessionStore(tmp_path)
    session = store.create("Pilot")
    recorder = Recorder(store)
    with pytest.raises(ValueError, match="duplicates"):
        recorder.start(session["id"], ["one", "one"])
    session["status"] = "completed"
    store.save(session)
    with pytest.raises(RecordingConflict):
        recorder.start(session["id"], ["one"])
    with pytest.raises(RecordingConflict):
        recorder.stop()
