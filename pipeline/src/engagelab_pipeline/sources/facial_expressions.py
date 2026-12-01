"""Publish local model scores for facial expressions in webcam frames."""

import math
from pathlib import Path

import numpy as np

EXPRESSION_SCHEMA = "engagelab.webcam.facial-expressions.v1"
MAX_EXPRESSION_RATE = 4.0
LABELS = ("Angry", "Disgusted", "Fearful", "Happy", "Neutral", "Sad", "Surprised")
MODEL_DIR = Path(__file__).with_name("models")
# Alignment template expected by the OpenCV Zoo facial expression model.
REFERENCE_POINTS = np.array(
    [
        [38.2946, 51.6963],
        [73.5318, 51.5014],
        [56.0252, 71.7366],
        [41.5493, 92.3655],
        [70.7299, 92.2041],
    ],
    dtype=np.float32,
)


def create_expression_stream_info(lsl, webcam_info, rate: float):
    """Describe the labels in model output order and map them to the webcam."""
    webcam_id = webcam_info.source_id()
    info = lsl.StreamInfo(
        "Facial expressions",
        "FacialExpressions",
        len(LABELS),
        rate,
        "double64",
        f"{webcam_id}-facial-expressions",
    )
    desc = info.desc()
    for key, value in {
        "schema": EXPRESSION_SCHEMA,
        "webcam_source_id": webcam_id,
        "model": "OpenCV Zoo MobileFaceNet Progressive Teacher (2022jul int8)",
        "face_detector": "OpenCV Zoo YuNet (2023mar); largest face",
        "timestamp_reference": "same LSL capture timestamp as corresponding webcam frame",
        "values": "softmax model scores for visible facial expressions",
        "missing_values": "NaN when the face cannot be detected or aligned",
    }.items():
        desc.append_child_value(key, value)
    channels = desc.append_child("channels")
    for label in LABELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", "score")
    return info


class FacialExpressions:
    """Detect a face, align its five landmarks, and classify the facial expression."""

    def __init__(self, cv2, outlet):
        self.cv2 = cv2
        self.outlet = outlet
        self.detector = cv2.FaceDetectorYN.create(
            str(MODEL_DIR / "face_detection_yunet.onnx"), "", (320, 320), 0.85
        )
        self.model = cv2.dnn.readNetFromONNX(str(MODEL_DIR / "facial_expression_int8.onnx"))

    def publish(self, frame, stamp: float):
        """Publish scores or a missing-value sample at the frame's capture time."""
        self.outlet.push_sample(self.measure(frame), timestamp=stamp)

    def measure(self, frame) -> list[float]:
        """Return normalized scores in LABELS order for the largest aligned face."""
        height, width = frame.shape[:2]
        scale = min(1.0, 480 / max(width, height))
        size = (round(width * scale), round(height * scale))
        if min(size) < 32:
            return [math.nan] * len(LABELS)
        if scale < 1:
            frame = self.cv2.resize(frame, size, interpolation=self.cv2.INTER_AREA)
        self.detector.setInputSize(size)
        _, faces = self.detector.detect(frame)
        if faces is None or not len(faces):
            return [math.nan] * len(LABELS)

        face = max(faces, key=lambda row: float(row[2]) * row[3])
        landmarks = face[4:14].reshape(5, 2)
        transform, _ = self.cv2.estimateAffinePartial2D(
            landmarks, REFERENCE_POINTS, method=self.cv2.LMEDS
        )
        if transform is None:
            return [math.nan] * len(LABELS)
        aligned = self.cv2.warpAffine(frame, transform, (112, 112))
        blob = self.cv2.dnn.blobFromImage(
            aligned, 1 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True
        )
        self.model.setInput(blob, "data")
        logits = self.model.forward("label").reshape(-1).astype(float)
        if logits.size != len(LABELS) or not np.isfinite(logits).all():
            return [math.nan] * len(LABELS)
        scores = np.exp(logits - logits.max())
        return (scores / scores.sum()).tolist()
