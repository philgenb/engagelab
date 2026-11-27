"""Keep a short in-memory preview of samples arriving at a recording inlet."""

from collections import deque
from math import isfinite

from .sources.input_activity import CHANNELS, INPUT_EVENT_SCHEMA

BUCKETS_PER_SECOND = 4
WINDOW_SECONDS = 12
WINDOW_BUCKETS = WINDOW_SECONDS * BUCKETS_PER_SECOND


def _finite(value):
    return value if isfinite(value) else None


class LiveStream:
    """Track arrival status, current readings, and recent display buckets for one source."""

    def __init__(self, info, *, video: bool, string_format: int):
        desc = info.desc()
        self.rate = info.nominal_srate()
        self.kind = "numeric"
        if video:
            self.kind = "video"
            self.labels = [("Frames", "fps")]
        elif info.channel_format() == string_format:
            self.kind = "text"
        elif (
            info.channel_count() == len(CHANNELS)
            and desc.child_value("schema") == INPUT_EVENT_SCHEMA
        ):
            self.kind = "input"
            self.labels = [
                ("Key presses", ""), ("Mouse clicks", ""),
                ("Mouse releases", ""), ("Pointer movement", "px"),
            ]
        if self.kind in {"numeric", "text"}:
            self.labels = []
            channel = desc.child("channels").child("channel")
            for index in range(info.channel_count()):
                label = channel.child_value("label").strip() or f"Channel {index + 1}"
                self.labels.append((label, channel.child_value("unit").strip()))
                channel = channel.next_sibling("channel")
        self.last_seen = None
        self.latest = [None] * len(self.labels)
        self.buckets = deque(maxlen=WINDOW_BUCKETS)

    def observe(self, samples: list[list], now: float) -> None:
        """Observe a nonempty chunk using its arrival time on the recorder's clock."""
        self.last_seen = now
        tick = int(now * BUCKETS_PER_SECOND)
        if self.kind == "text":
            self.latest = [value[:120] for value in samples[-1]]
            return
        if self.kind == "video":
            values = [len(samples)]
        elif self.kind == "input":
            values = [0, 0, 0, 0.0]
            for keys, clicks, distance, _, button_state in samples:
                values[0] += _finite(keys) or 0
                values[1] += _finite(clicks) or 0
                values[2] += button_state == -1
                values[3] += _finite(distance) or 0
        else:
            self.latest = [_finite(value) for value in samples[-1]]
            values = self.latest
        if self.buckets and self.buckets[-1][0] == tick:
            if self.kind != "numeric":
                values = [a + b for a, b in zip(self.buckets[-1][1], values, strict=True)]
            self.buckets[-1] = (tick, values)
        else:
            self.buckets.append((tick, values))

    def snapshot(self, now: float, started_at: float) -> dict:
        """Return JSON-safe readings and distinguish quiet event streams from stalls."""
        age = None if self.last_seen is None else max(0, now - self.last_seen)
        continuous = self.rate > 0 or self.kind == "video"
        timeout = max(5, 3 / self.rate) if self.rate > 0 else 5
        if continuous and (now - started_at if age is None else age) > timeout:
            status = "stalled"
        elif age is None:
            status = "waiting"
        elif age > timeout:
            status = "idle"
        else:
            status = "receiving"

        tick = int(now * BUCKETS_PER_SECOND)
        by_tick = dict(self.buckets)
        history = [by_tick.get(i) for i in range(tick - WINDOW_BUCKETS + 1, tick + 1)]
        lanes = []
        for index, (label, unit) in enumerate(self.labels):
            lane = {"label": label, "unit": unit, "value": self.latest[index]}
            if self.kind != "text":
                points = [bucket[index] if bucket is not None else None for bucket in history]
                lane["points"] = points
                if self.kind in {"input", "video"} and age is not None:
                    previous_second = points[-BUCKETS_PER_SECOND - 1 : -1]
                    lane["value"] = sum(value or 0 for value in previous_second)
            lanes.append(lane)
        return {
            "kind": self.kind,
            "status": status,
            "age_seconds": age,
            "window_seconds": WINDOW_SECONDS,
            "lanes": lanes,
        }
