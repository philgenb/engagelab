import threading
from types import SimpleNamespace
from uuid import uuid4

import pytest
from engagelab_pipeline.lsl import discover
from engagelab_pipeline.recorder import Recorder
from engagelab_pipeline.sources import input_activity
from engagelab_pipeline.storage import SessionStore
from engagelab_pipeline.xdf import load_recording, session_samples


def test_input_activity_counts_presses_and_distance_in_fixed_windows():
    now = 10.0
    activity = input_activity.InputActivity(lambda: now)
    activity.key_pressed("a", False)
    activity.key_pressed("a", False)
    activity.mouse_clicked(0, 0, "left", True, False)
    activity.mouse_clicked(0, 0, "left", False, False)
    activity.mouse_moved(2, 4, False)
    activity.mouse_moved(5, 8, False)
    assert activity.drain() == []

    now = 11.0
    activity.mouse_moved(8, 12, False)
    assert activity.drain() == [(11.0, [2.0, 1.0, 5.0])]

    now = 13.4
    assert activity.drain() == [(12.0, [0.0, 0.0, 5.0]), (13.0, [0.0, 0.0, 0.0])]


@pytest.mark.integration
def test_input_activity_is_discovered_and_recorded_in_xdf(tmp_path, monkeypatch):
    callbacks = {}

    class DesktopListener(threading.Thread):
        def __init__(self, **handlers):
            super().__init__(daemon=True)
            self.stopped = threading.Event()
            callbacks.update(handlers)

        def run(self):
            self.stopped.wait()

        def stop(self):
            self.stopped.set()

    device = SimpleNamespace(Listener=DesktopListener)
    monkeypatch.setattr(input_activity, "capture_dependencies", lambda: (device, device))
    publisher_id = uuid4()
    monkeypatch.setattr(input_activity, "uuid4", lambda: publisher_id)
    stop = threading.Event()
    publisher = threading.Thread(
        target=input_activity.run_input_activity, args=(stop,), daemon=True
    )
    publisher.start()
    recorder = Recorder(SessionStore(tmp_path))
    try:
        streams = [
            stream
            for stream in discover(timeout=2.0)
            if stream["source_id"] == f"engagelab-input-{publisher_id.hex}"
        ]
        assert len(streams) == 1
        stream = streams[0]
        assert stream["name"] == "Input Activity"
        session = recorder.store.create("Input XDF integration")
        recorder.start(session["id"], [stream["uid"]])
        stop.wait(1.1)
        callbacks["on_press"]("a", False)
        callbacks["on_click"](0, 0, "left", True, False)
        callbacks["on_move"](0, 0, False)
        callbacks["on_move"](3, 4, False)
        stop.wait(2.2)
        result = recorder.stop()
        assert result["status"] == "completed", result.get("error")
        data, start, end = load_recording(recorder.store.directory(session["id"]), result)
        recorded = data[stream["uid"]]
        channels = recorded["info"]["desc"][0]["channels"][0]["channel"]
        assert [channel["label"][0] for channel in channels] == [
            "key_presses",
            "mouse_clicks",
            "mouse_distance_px",
        ]
        values, times = session_samples(recorded, start, end)
        assert [sum(values[:, index]) for index in range(3)] == [1.0, 1.0, 5.0]
        assert [0.0, 0.0, 0.0] in values.tolist()
        assert len(times) == result["streams"][0]["sample_count"]
        assert (times >= 1).all()
    finally:
        recorder.close()
        stop.set()
        publisher.join(timeout=3)
        assert not publisher.is_alive()
