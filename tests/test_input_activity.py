import threading
import time
from types import SimpleNamespace

import pytest
from engagelab_backend.app import create_app
from engagelab_pipeline.sources import input_activity
from engagelab_pipeline.xdf import load_recording, session_samples
from fastapi.testclient import TestClient


def test_input_activity_publishes_press_and_release_at_their_own_times():
    now = 10.0
    events = []
    activity = input_activity.InputActivity(
        lambda: now, lambda sample, timestamp: events.append((timestamp, sample))
    )
    activity.key_pressed("a", False)
    activity.mouse_clicked(0, 0, "left", True, False)
    now = 10.1
    activity.mouse_clicked(0, 0, "left", False, False)
    activity.mouse_moved(2, 4, False)
    now = 10.3
    activity.mouse_clicked(5, 8, "right", True, False)
    activity.mouse_moved(5, 8, False)
    assert events == [
        (10.0, [1, 0, 0, 0, 0]),
        (10.0, [0, 1, 0, 1, 1]),
        (10.1, [0, 0, 0, 1, -1]),
        (10.3, [0, 1, 0, 2, 1]),
        (10.3, [0, 0, 5, 0, 0]),
    ]


@pytest.mark.integration
def test_template_records_raw_clicks_and_markers_and_rebins_them(tmp_path, monkeypatch):
    callbacks = {}
    listeners = []

    class DesktopListener(threading.Thread):
        def __init__(self, **handlers):
            super().__init__(daemon=True)
            self.stopped = threading.Event()
            callbacks.update(handlers)
            listeners.append(self)

        def run(self):
            self.stopped.wait()

        def stop(self):
            self.stopped.set()

    device = SimpleNamespace(Listener=DesktopListener)
    monkeypatch.setattr(input_activity, "capture_dependencies", lambda: (device, device))
    app = create_app(tmp_path)
    with TestClient(app) as client:
        session = client.post(
            "/api/sessions",
            json={
                "name": "Input XDF integration",
                "participant_id": "P01",
                "game_id": "test-game",
                "game_url": "https://example.org/game",
                "input_window_seconds": 2,
            },
        ).json()
        base = f"/api/sessions/{session['id']}"
        response = client.post(f"{base}/start", json={"input_activity": True})
        assert response.status_code == 200, response.text
        started = response.json()
        [stream] = started["streams"]
        assert stream["name"] == "Input Activity"
        assert started["participant_id"] == "P01"
        assert started["game_id"] == "test-game"
        assert started["game_url"] == "https://example.org/game"
        assert client.post(f"{base}/markers", json={"label": "baseline_start"}).status_code == 200
        for label in ("questionnaire_start", "questionnaire_end"):
            assert client.post(f"{base}/markers", json={"label": label}).status_code == 422
        callbacks["on_press"]("a", False)
        callbacks["on_click"](0, 0, "left", True, False)
        callbacks["on_click"](0, 0, "left", False, False)
        time.sleep(0.16)
        callbacks["on_press"]("b", False)
        callbacks["on_click"](0, 0, "right", True, False)
        callbacks["on_click"](0, 0, "right", False, False)
        callbacks["on_move"](0, 0, False)
        callbacks["on_move"](3, 4, False)
        assert client.post(f"{base}/markers", json={"label": "game_start"}).status_code == 200
        for invalid in ("   ", "start", "game_end", "questionnaire_end", "bad\0label"):
            assert client.post(
                f"{base}/markers", json={"label": invalid, "custom": True}
            ).status_code == 422
        for label in ("  Münze gefunden  ", "Münze gefunden"):
            marker = client.post(f"{base}/markers", json={"label": label, "custom": True})
            assert marker.status_code == 200, marker.text
            assert marker.json()["label"] == "Münze gefunden"
        deadline = time.monotonic() + 2
        while True:
            response = client.get("/api/recording?include_live=true")
            assert response.status_code == 200, response.text
            [preview] = response.json()["streams"]
            if preview["sample_count"] >= 7 or time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        assert preview["sample_count"] == 7
        assert preview["live"]["status"] == "receiving"
        totals = [sum(value or 0 for value in lane["points"]) for lane in preview["live"]["lanes"]]
        assert totals == [2, 2, 2, 5]
        assert "live" not in client.get("/api/recording").json()["streams"][0]
        result = client.post("/api/recording/stop").json()
        assert result["status"] == "completed", result.get("error")
        assert "live" not in result["streams"][0]
        assert client.post(f"{base}/markers", json={"label": "game_end"}).status_code == 409
        directory = app.state.store.directory(session["id"])
        data, start, end = load_recording(directory, result)
        recorded = data[stream["uid"]]
        values, times = session_samples(recorded, start, end)
        assert values[:, 1].tolist() == [0, 1, 0, 0, 1, 0, 0]
        assert values[:, 3].tolist() == [0, 1, 1, 0, 2, 2, 0]
        assert times[3] > times[0]
        assert len(times) == result["streams"][0]["sample_count"]
        sources = client.get(f"{base}/input-events/streams")
        assert sources.status_code == 200, sources.text
        assert sources.json() == [{"uid": stream["uid"], "name": "Input Activity"}]
        event_url = f"{base}/input-events?stream_uid={stream['uid']}"
        response = client.get(event_url)
        assert response.status_code == 200, response.text
        raw = response.json()
        assert raw["total"] == 7
        assert [event["values"] for event in raw["events"]] == values.tolist()
        assert [event["seconds"] for event in raw["events"]] == times.tolist()
        clicks = client.get(f"{event_url}&kind=clicks&limit=1&offset=1").json()
        assert clicks == {"offset": 1, "total": 2, "events": [raw["events"][4]]}
        at = client.get(f"{event_url}&limit=1&at_seconds={times[3]}").json()
        assert at == {"offset": 3, "total": 7, "events": [raw["events"][3]]}
        key_presses = client.get(f"{base}/metrics?include_key_presses=true").json()["streams"][0]
        assert key_presses["key_press_points"] == [[times[0], 1], [times[3], 1]]
        response = client.get(f"{base}/metrics?include_input_events=true&input_window_seconds=5")
        assert response.status_code == 200, response.text
        [source] = response.json()["streams"]
        [keys, clicks, releases, movement] = source["raw_input_channels"]
        assert keys["points"] == key_presses["key_press_points"]
        assert clicks["points"] == [[times[1], 1], [times[4], 1]]
        assert releases["points"] == [[times[2], 1], [times[5], 1]]
        assert movement["points"] == [[times[6], 5]]
        assert source["channels"][1]["points"][0] == [0, 2]
        for query, width in [("", 2), ("?input_window_seconds=5", 5)]:
            response = client.get(f"{base}/metrics{query}")
            assert response.status_code == 200, response.text
            metrics = response.json()
            [source] = metrics["streams"]
            assert source["input_window_seconds"] == width
            assert source["channels"][1]["points"][0] == [0, 2]
            assert [marker["label"] for marker in metrics["markers"]] == [
                "baseline_start",
                "game_start",
                "Münze gefunden",
                "Münze gefunden",
            ]
        narrow = client.get(f"{base}/metrics?input_window_seconds=0.1").json()
        points = narrow["streams"][0]["channels"][1]["points"]
        assert [value for _, value in points if value] == [1, 1]
    assert len(listeners) == 2
    assert not any(listener.is_alive() for listener in listeners)
