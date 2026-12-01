"""Test webcam recording with synthetic camera frames, without accessing hardware."""

import json
import math
import socket
import time
from types import SimpleNamespace

import pytest
from engagelab_backend.app import create_app
from engagelab_pipeline.sources.facial_expressions import (
    LABELS,
    REFERENCE_POINTS,
    FacialExpressions,
)
from engagelab_pipeline.sources.head_tracking import HeadTracking
from engagelab_pipeline.sources.screen import ScreenConfig, ScreenService
from engagelab_pipeline.sources.video_control import (
    SCREEN_SCHEMA,
    WEBCAM_SCHEMA,
    VideoCaptureError,
    VideoClient,
)
from engagelab_pipeline.sources.webcam import WebcamConfig, WebcamService
from engagelab_pipeline.storage import SessionStore
from engagelab_pipeline.xdf import load_recording, session_samples
from fastapi.testclient import TestClient


class FakeCamera:
    def __init__(self, frame, opened=True):
        self.frame = frame
        self.opened = opened
        self.released = False
        self.settings = {}

    def isOpened(self):
        return self.opened

    def set(self, key, value):
        self.settings[key] = value
        return True

    def read(self):
        return self.frame is not None, self.frame

    def release(self):
        self.released = True


def camera_service(tmp_path, monkeypatch, *, opened=True):
    pytest.importorskip("av")
    cv2 = pytest.importorskip("cv2")
    image = pytest.importorskip("PIL.Image")
    np = pytest.importorskip("numpy")
    frame = np.full((24, 32, 3), (0, 0, 255), dtype=np.uint8)
    cameras = []

    def open_camera(_):
        camera = FakeCamera(frame.copy(), opened=opened)
        cameras.append(camera)
        return camera

    monkeypatch.setattr(cv2, "VideoCapture", open_camera)
    stamps = iter([100.0, 100.13, 100.3, 100.5])
    service = WebcamService(
        WebcamConfig(width=64, height=48, data_dir=tmp_path),
        cv2,
        image,
        SimpleNamespace(local_clock=lambda: next(stamps)),
    )
    return service, cameras, image


def test_webcam_is_lazy_stops_releases_and_restarts(tmp_path, monkeypatch):
    av = pytest.importorskip("av")
    service, cameras, _ = camera_service(tmp_path, monkeypatch)
    store = SessionStore(tmp_path)
    first = store.create("First webcam session")
    markers = []
    outlet = SimpleNamespace(
        push_sample=lambda values, timestamp: markers.append((values, timestamp))
    )
    service.capture_frame(outlet)
    assert not cameras
    service.start(first["id"], 0)
    try:
        service.capture_frame(outlet)
        service.capture_frame(outlet)
        assert service.preview.startswith(b"\xff\xd8")
    finally:
        result = service.stop(first["id"])
    assert cameras[0].released
    assert result["video_status"] == "ready"
    assert markers == [([0], 100.0), ([1], 100.13)]
    with av.open(str(store.directory(first["id"]) / result["video_file"])) as video:
        frames = list(video.decode(video=0))
        assert [float(frame.pts * frame.time_base) for frame in frames] == pytest.approx([0, 0.13])
        rgb = frames[0].to_ndarray(format="rgb24")
        assert rgb[24, 32, 0] > 200
        assert rgb[24, 32, 2] < 20
    second = store.create("Second webcam session")
    service.start(second["id"], 0)
    try:
        assert service.preview is None
        service.capture_frame(outlet)
    finally:
        service.stop(second["id"])
    assert markers[-1] == ([0], 100.3)
    assert cameras[-1].released


def test_unavailable_camera_and_expired_start_leave_no_active_capture(tmp_path, monkeypatch):
    service, cameras, _ = camera_service(tmp_path, monkeypatch, opened=False)
    store = SessionStore(tmp_path)
    session = store.create("Unavailable camera")
    with pytest.raises(VideoCaptureError, match="Cannot open webcam"):
        service.start(session["id"], 0)
    assert cameras[0].released
    assert service.writer is None
    assert not list(store.directory(session["id"]).glob("*.mp4"))
    service, cameras, _ = camera_service(tmp_path, monkeypatch)
    with pytest.raises(VideoCaptureError, match="timed out"):
        service.start(session["id"], 0, start_deadline=time.monotonic() - 1)
    assert cameras[0].released
    assert service.writer is None


def test_camera_disconnect_reports_failure_and_releases_device(tmp_path, monkeypatch):
    service, cameras, _ = camera_service(tmp_path, monkeypatch)
    session = SessionStore(tmp_path).create("Disconnected camera")
    service.start(session["id"], 0)
    outlet = SimpleNamespace(push_sample=lambda *_args, **_kwargs: None)
    service.capture_frame(outlet)
    cameras[0].frame = None
    service.capture_frame(outlet)
    assert service.writer is None
    assert cameras[0].released
    result = service.stop(session["id"])
    assert result["video_status"] == "failed"
    assert "disconnected" in result["video_error"]


def test_head_tracking_measures_position_and_resets_movement_when_face_is_lost():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    frame = np.zeros((60, 80, 3), dtype=np.uint8)
    tracking = HeadTracking(cv2, None, rate=10)
    assert tracking.measure(frame, 0)[4] == 0
    faces = iter([[(0, 0, 24, 24), (20, 10, 32, 32)], [(28, 10, 32, 32)], [], [(40, 10, 32, 32)]])
    tracking.detector = SimpleNamespace(detectMultiScale=lambda *_args, **_kwargs: next(faces))

    x, y, width, speed, detected = tracking.measure(frame, 1)
    assert (x, y, width, detected) == pytest.approx((45, 100 * 26 / 60, 40, 1))
    assert math.isnan(speed)
    x, _, _, speed, _ = tracking.measure(frame, 1.1)
    alpha = 1 - math.exp(-0.1 / 0.12)
    assert x == pytest.approx(45 + 10 * alpha)
    assert speed == pytest.approx(80 * alpha)
    missing = tracking.measure(frame, 1.2)
    assert all(map(math.isnan, missing[:4]))
    assert missing[4] == 0
    assert math.isnan(tracking.measure(frame, 1.3)[3])


def test_facial_expressions_publishes_scores_or_missing_values_with_the_frame_timestamp():
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    samples = []
    analysis = FacialExpressions(
        cv2,
        SimpleNamespace(push_sample=lambda values, timestamp: samples.append((values, timestamp))),
    )
    frame = np.zeros((112, 112, 3), dtype=np.uint8)
    analysis.publish(frame, 100)
    assert samples[0][1] == 100
    assert len(samples[0][0]) == len(LABELS)
    assert all(map(math.isnan, samples[0][0]))

    face = np.array([4, 4, 104, 104, *REFERENCE_POINTS.ravel(), 0.99], dtype=np.float32)
    analysis.detector = SimpleNamespace(
        setInputSize=lambda _size: None, detect=lambda _frame: (1, np.array([face]))
    )
    analysis.publish(frame, 100.25)
    scores, timestamp = samples[1]
    assert timestamp == 100.25
    assert len(scores) == len(LABELS)
    assert all(0 <= score <= 1 for score in scores)
    assert sum(scores) == pytest.approx(1.0)


@pytest.mark.integration
def test_webcam_template_records_derived_streams_on_the_video_clock(tmp_path, monkeypatch):
    cv2 = pytest.importorskip("cv2")
    pytest.importorskip("av")
    pytest.importorskip("PIL.Image")
    np = pytest.importorskip("numpy")
    camera = FakeCamera(np.zeros((48, 64, 3), dtype=np.uint8))
    monkeypatch.setattr(cv2, "VideoCapture", lambda _device: camera)
    detections = iter([[(8, 8, 24, 24)], [], [(16, 8, 24, 24)]])
    monkeypatch.setattr(
        cv2,
        "CascadeClassifier",
        lambda _path: SimpleNamespace(
            empty=lambda: False,
            detectMultiScale=lambda *_args, **_kwargs: next(detections, [(16, 8, 24, 24)]),
        ),
    )
    scores = [0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    monkeypatch.setattr(FacialExpressions, "measure", lambda _analysis, _frame: scores)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        session = client.post("/api/sessions", json={"name": "Webcam analysis test"}).json()
        base = f"/api/sessions/{session['id']}"
        response = client.post(
            f"{base}/start",
            json={
                "webcam": {
                    "width": 64,
                    "height": 48,
                    "head_tracking": True,
                    "rppg": True,
                    "facial_expressions": True,
                }
            },
        )
        assert response.status_code == 200, response.text
        webcam, head, rppg, expressions = response.json()["streams"]
        assert (webcam["type"], head["type"], head["channel_count"]) == (
            "Webcam",
            "HeadTracking",
            5,
        )
        assert (rppg["type"], rppg["channel_count"]) == ("RPPG", 2)
        assert (expressions["type"], expressions["channel_count"]) == (
            "FacialExpressions",
            len(LABELS),
        )

        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            _, live_head, _, live_expressions = client.get(
                "/api/recording?include_live=true"
            ).json()["streams"]
            if live_head["sample_count"] >= 3 and live_expressions["sample_count"] > 0:
                break
            time.sleep(0.05)
        assert live_head["sample_count"] >= 3
        assert live_head["live"]["lanes"][-1]["label"] == "Face detected"
        assert live_expressions["sample_count"] > 0
        assert [lane["label"] for lane in live_expressions["live"]["lanes"]] == list(LABELS)
        finished = client.post("/api/recording/stop").json()
        assert finished["status"] == "completed", finished.get("error")
        assert camera.released
        directory = app.state.store.directory(session["id"])
        streams, start, end = load_recording(directory, finished)
        _, video_times = session_samples(streams[webcam["uid"]], start, end)
        values, head_times = session_samples(streams[head["uid"]], start, end)
        assert values[:3, 4].tolist() == [1, 0, 1]
        assert all(np.min(np.abs(video_times - stamp)) < 0.01 for stamp in head_times)
        pulse, pulse_times = session_samples(streams[rppg["uid"]], start, end)
        assert len(pulse_times) > 0
        assert np.isnan(pulse[:, 0]).all()
        assert all(np.min(np.abs(video_times - stamp)) < 0.01 for stamp in pulse_times)
        expression_values, expression_times = session_samples(
            streams[expressions["uid"]], start, end
        )
        assert len(expression_times) > 0
        assert expression_values[0].tolist() == scores
        assert all(np.min(np.abs(video_times - stamp)) < 0.01 for stamp in expression_times)
        head_metrics, pulse_metrics, expression_metrics = client.get(f"{base}/metrics").json()[
            "streams"
        ]
        assert head_metrics["name"] == "Head tracking"
        assert head_metrics["channels"][0]["label"] == "Head position X"
        assert any(value is None for _, value in head_metrics["channels"][0]["points"])
        assert pulse_metrics["channels"][0]["label"] == "rPPG signal quality"
        assert [channel["label"] for channel in expression_metrics["channels"]] == list(LABELS)


def test_webcam_and_screen_write_separate_videos_in_one_session(tmp_path, monkeypatch):
    webcam, cameras, image = camera_service(tmp_path, monkeypatch)
    session = SessionStore(tmp_path).create("Multimodal session")
    screen = ScreenService(ScreenConfig(data_dir=tmp_path), (64, 48))
    outlet = SimpleNamespace(push_sample=lambda *_args, **_kwargs: None)
    screen.start(session["id"], 0)
    webcam.start(session["id"], 1)
    try:
        with screen.lock:
            screen.write_image(image.new("RGB", (64, 48), "blue"), 100.0, outlet)
        webcam.capture_frame(outlet)
    finally:
        screen_result = screen.stop(session["id"])
        webcam_result = webcam.stop(session["id"])
    assert cameras[0].released
    assert screen_result["video_file"] == "stream_00.mp4"
    assert webcam_result["video_file"] == "stream_01.mp4"
    assert screen_result["video_status"] == webcam_result["video_status"] == "ready"
    for index in [0, 1]:
        path = SessionStore(tmp_path).directory(session["id"]) / f"stream_{index:02d}.frames.jsonl"
        assert json.loads(path.read_text())["frame_index"] == 0


@pytest.mark.parametrize("schema", [SCREEN_SCHEMA, WEBCAM_SCHEMA])
def test_recorder_recognizes_both_video_source_schemas(schema):
    metadata = {
        "schema": schema,
        "capture_host": socket.gethostname(),
        "control_port": "12345",
        "control_token": "test-token",
    }
    info = SimpleNamespace(
        desc=lambda: SimpleNamespace(child_value=lambda key: metadata.get(key, ""))
    )
    assert isinstance(VideoClient.from_info(info), VideoClient)
    metadata["capture_host"] = "another-computer"
    with pytest.raises(VideoCaptureError, match="same computer"):
        VideoClient.from_info(info)


@pytest.mark.parametrize(
    "options",
    [
        {"device": -1},
        {"fps": 0},
        {"fps": float("nan")},
        {"width": 1279},
        {"height": 0},
        {"crf": 52},
    ],
)
def test_invalid_webcam_configuration_is_rejected(options):
    with pytest.raises(ValueError):
        WebcamConfig(**options)
