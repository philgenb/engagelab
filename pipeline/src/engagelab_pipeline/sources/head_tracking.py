"""Derive two-dimensional head measurements from recorded webcam frames."""

import logging
import math
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .rppg import WebcamPulse
from .video_control import VideoCaptureError

HEAD_TRACKING_SCHEMA = "engagelab.webcam.head-tracking.v1"
MAX_RATE = 10.0
CHANNELS = (
    ("Head position X", "% width"),
    ("Head position Y", "% height"),
    ("Face width", "% width"),
    ("Head movement speed", "% diagonal/s"),
    ("Face detected", "0/1"),
)


def create_head_stream_info(lsl, webcam_info, rate: float):
    """Describe a numeric stream with the same capture times as its parent webcam."""
    webcam_id = webcam_info.source_id()
    info = lsl.StreamInfo(
        "Head tracking", "HeadTracking", len(CHANNELS), rate, "double64", f"{webcam_id}-head"
    )
    desc = info.desc()
    for key, value in {
        "schema": HEAD_TRACKING_SCHEMA,
        "webcam_source_id": webcam_id,
        "timestamp_reference": "same LSL capture timestamp as corresponding webcam frame",
        "sampling": "nominal rate is the upper bound; busy frames may be skipped",
        "detector": "OpenCV Haar frontal face cascade; largest detection",
        "position_reference": "face center, origin at top left of unpadded camera image",
        "position_smoothing": "exponential smoothing with time constant 0.12 s",
        "motion_reference": "image-plane speed of the smoothed face center",
        "missing_values": "NaN when the face or its movement cannot be measured",
    }.items():
        desc.append_child_value(key, value)
    channels = desc.append_child("channels")
    for label, unit in CHANNELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return info


class HeadTracking:
    """Share one face detector between head measurements and webcam pulse."""

    def __init__(self, cv2, outlet, rate: float, *, rppg: WebcamPulse | None = None):
        self.cv2 = cv2
        self.outlet = outlet
        self.period = 1 / rate
        self.rppg = rppg
        model = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        self.detector = cv2.CascadeClassifier(str(model))
        if self.detector.empty():
            raise VideoCaptureError("Could not load the OpenCV webcam face detector")
        self.executor: ThreadPoolExecutor | None = None
        self.pending: Future[None] | None = None
        self.previous: tuple[float, float, float] | None = None
        self.face: tuple[float, float, float, float] | None = None
        self.next_sample = 0.0
        self.next_detection = 0.0

    def start(self):
        """Start a fresh face measurement history for the camera session."""
        self.pending = None
        self.previous = None
        self.face = None
        self.next_sample = 0.0
        self.next_detection = 0.0
        if self.rppg is not None:
            self.rppg.reset()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="engagelab-head")

    def stop(self):
        """Finish the last submitted measurement before the XDF is closed."""
        if self.executor is not None:
            self.executor.shutdown(wait=True)
            self.executor = None
            self.pending = None

    def submit(self, frame, stamp: float):
        """Sample within the rate limit and skip frames while detection is busy."""
        if self.executor is None or stamp < self.next_sample:
            return
        if self.pending is not None and (not self.pending.done() or self.pending.exception()):
            return
        if self.rppg is None:
            self.next_sample = stamp + self.period
        self.pending = self.executor.submit(self._publish_frame, frame, stamp)

    def _publish_frame(self, frame, stamp: float):
        """Publish the result with capture time, regardless of inference latency."""
        try:
            moved = False
            if stamp >= self.next_detection:
                previous = self.face
                head = self.measure(frame, stamp)
                self.next_detection = stamp + self.period
                if self.outlet is not None:
                    self.outlet.push_sample(head, timestamp=stamp)
                if previous is not None and self.face is not None:
                    x, y, w, h = self.face
                    px, py, pw, ph = previous
                    shift = math.hypot(
                        (x + w / 2 - px - pw / 2) / pw, (y + h / 2 - py - ph / 2) / ph
                    )
                    moved = shift > 0.2 or abs(w / pw - 1) > 0.2
            if self.rppg is not None:
                self.rppg.observe(frame, stamp, None if moved else self.face)
        except Exception:
            logging.getLogger(__name__).exception("Webcam face measurements stopped processing")
            raise

    def measure(self, frame, stamp: float) -> list[float]:
        """Measure the largest face and its stabilized image-plane movement."""
        height, width = frame.shape[:2]
        scale = min(1.0, 360 / max(width, height))
        if scale < 1:
            frame = self.cv2.resize(
                frame,
                (max(1, round(width * scale)), max(1, round(height * scale))),
                interpolation=self.cv2.INTER_AREA,
            )
        gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
        faces = self.detector.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24)
        )
        if not len(faces):
            self.previous = None
            self.face = None
            return [math.nan, math.nan, math.nan, math.nan, 0.0]

        x, y, face_width, face_height = map(
            float, max(faces, key=lambda face: float(face[2]) * face[3])
        )
        self.face = (
            x / gray.shape[1],
            y / gray.shape[0],
            face_width / gray.shape[1],
            face_height / gray.shape[0],
        )
        center_x = (x + face_width / 2) / gray.shape[1]
        center_y = (y + face_height / 2) / gray.shape[0]
        speed = math.nan
        if self.previous is not None:
            previous_stamp, previous_x, previous_y = self.previous
            elapsed = stamp - previous_stamp
            if 0 < elapsed <= 2.5 * self.period:
                alpha = 1 - math.exp(-elapsed / 0.12)
                center_x = previous_x + alpha * (center_x - previous_x)
                center_y = previous_y + alpha * (center_y - previous_y)
                distance = math.hypot(
                    (center_x - previous_x) * width, (center_y - previous_y) * height
                )
                speed = 100 * distance / (math.hypot(width, height) * elapsed)
        self.previous = (stamp, center_x, center_y)
        return [100 * center_x, 100 * center_y, 100 * face_width / gray.shape[1], speed, 1.0]
