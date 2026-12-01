"""Extract numeric channels on the same session timeline as recorded video."""

from pathlib import Path
from typing import Literal
from xml.etree import ElementTree

import numpy as np

from .sources.input_activity import INPUT_EVENT_CHANNEL_COUNTS, KEY_RELEASE_CHANNEL
from .storage import legacy_samples
from .xdf import RECORDING_MARKERS, info_value, load_recording, session_samples

MAX_POINTS = 2400
RAW_INPUT_TRACK_START = 5  # Keep the original raw tracks' saved layout IDs.
InputEventKind = Literal[
    "all", "clicks", "mouse_buttons", "key_presses", "key_releases", "mouse_moves"
]


def _plot_points(times, values, rate: float) -> list[list[float | None]]:
    """Retain bucket extrema and mark breaks between disconnected observations."""
    valid = np.flatnonzero(np.isfinite(values))
    if not len(valid):
        return []
    breaks = np.diff(valid) > 1
    if rate > 0:
        breaks |= np.diff(times[valid]) > 2.5 / rate
    segments = np.concatenate(([0], np.cumsum(breaks)))
    keep = np.arange(len(valid))
    if len(keep) > MAX_POINTS:
        extrema = [0, len(keep) - 1]
        for bucket in np.array_split(keep, (MAX_POINTS - 2) // 2):
            bucket_values = values[valid[bucket]]
            extrema.extend((bucket[np.argmin(bucket_values)], bucket[np.argmax(bucket_values)]))
        keep = np.unique(extrema)
    points = []
    previous_segment = segments[keep[0]]
    for index in keep:
        row = valid[index]
        timestamp = float(times[row])
        if segments[index] != previous_segment:
            points.append([(points[-1][0] + timestamp) / 2, None])
        points.append([timestamp, float(values[row])])
        previous_segment = segments[index]
    return points


def _xdf_channels(stream: dict) -> list[tuple[str, str]]:
    """Read any labels and units in the XDF stream header."""
    description = (stream["info"].get("desc") or [None])[0]
    if not isinstance(description, dict):
        return []
    channels = (description.get("channels") or [None])[0]
    if not isinstance(channels, dict):
        return []
    return [
        ((channel.get("label") or [""])[0], (channel.get("unit") or [""])[0])
        for channel in channels.get("channel", [])
        if isinstance(channel, dict)
    ]


def _input_channel_count(stream: dict) -> int | None:
    """Look up the width of either recorded Input Activity schema."""
    description = (stream["info"].get("desc") or [None])[0]
    if not isinstance(description, dict):
        return None
    schema = (description.get("schema") or [None])[0]
    return INPUT_EVENT_CHANNEL_COUNTS.get(schema)


def load_raw_input_streams(directory: Path, session: dict) -> list[dict]:
    """List the saved streams that contain raw input events."""
    if session.get("recording_format") != "xdf":
        return []
    recorded, _, _ = load_recording(directory, session)
    return [
        {"uid": stream["uid"], "name": stream["name"]}
        for stream in session["streams"]
        if _input_channel_count(recorded[stream["uid"]]) is not None
    ]


def load_raw_input_events(
    directory: Path,
    session: dict,
    uid: str,
    kind: InputEventKind,
    offset: int,
    limit: int,
    at_seconds: float | None = None,
) -> dict:
    """Page through original input samples with clock-corrected session times."""
    if session.get("recording_format") != "xdf":
        raise FileNotFoundError("No raw input events are available for this session")
    if not any(stream["uid"] == uid for stream in session["streams"]):
        raise FileNotFoundError("Input stream not found in this session")
    recorded, start, stop = load_recording(directory, session)
    stream = recorded[uid]
    channels = _input_channel_count(stream)
    if channels is None:
        raise FileNotFoundError("This stream does not contain raw input events")
    values, times = session_samples(stream, start, stop)
    if not len(times):
        return {"offset": 0, "total": 0, "events": []}
    if not isinstance(values, np.ndarray) or values.shape != (len(times), channels):
        raise ValueError("Invalid raw input event dimensions")
    if kind != "all":
        channel = {
            "clicks": 1,
            "mouse_buttons": 4,
            "key_presses": 0,
            "key_releases": KEY_RELEASE_CHANNEL,
            "mouse_moves": 2,
        }[kind]
        if channel >= channels:
            return {"offset": 0, "total": 0, "events": []}
        selected = values[:, channel] != 0
        values, times = values[selected], times[selected]
    if not len(times):
        return {"offset": 0, "total": 0, "events": []}
    order = np.argsort(times, kind="stable")
    if at_seconds is not None:
        position = np.searchsorted(times[order], at_seconds, side="left")
        offset = min(position, len(times) - 1) // limit * limit
    page = order[offset : offset + limit]
    if not np.all(np.isfinite(values[page])):
        raise ValueError("Non-finite raw input values")
    return {
        "offset": int(offset),
        "total": len(times),
        "events": [{"seconds": float(times[row]), "values": values[row].tolist()} for row in page],
    }


def _legacy_channels(directory: Path, index: int) -> list[tuple[str, str]]:
    """Read optional LSL channel descriptions stored beside legacy samples."""
    path = directory / f"stream_{index:02d}.xml"
    if path.is_file() and path.resolve().parent == directory:
        try:
            root = ElementTree.parse(path)
        except ElementTree.ParseError:
            return []
        return [
            (channel.findtext("label", ""), channel.findtext("unit", ""))
            for channel in root.findall("./desc/channels/channel")
        ]
    return []


def _input_totals(times, values, duration: float, window: float):
    """Sum events in half-open windows anchored at the session start."""
    count = int(np.ceil(duration / window))
    if not count:
        return np.empty(0), np.empty((0, 3))
    starts = np.arange(count) * window
    buckets = np.searchsorted(starts, times, side="right") - 1
    totals = np.column_stack(
        [np.bincount(buckets, weights=values[:, channel], minlength=count) for channel in range(3)]
    )
    return starts, totals


def _event_points(times, values) -> list[list[float]]:
    """Keep positive event values at their original session timestamps."""
    events = (values > 0) & np.isfinite(values)
    return np.column_stack((times[events], values[events])).tolist()


def load_session_metrics(
    directory: Path,
    session: dict,
    input_window_seconds: float | None = None,
    include_key_presses: bool = False,
    include_input_events: bool = False,
) -> dict:
    """Return plottable numeric samples from XDF or older JSON Lines sessions."""
    directory = directory.resolve()
    duration = session.get("duration_seconds") or 0
    xdf = session.get("recording_format") == "xdf"
    markers = []
    window = input_window_seconds or session.get("input_window_seconds", 1.0)
    if not 0.1 <= window <= 3600:
        raise ValueError("Invalid input window")
    if xdf:
        recorded, start, stop = load_recording(directory, session)
        duration = stop - start
        marker_stream = next(
            (
                stream
                for stream in recorded.values()
                if info_value(stream, "source_id") == session.get("session_marker_source_id")
            ),
            None,
        )
        if marker_stream is not None:
            labels, times = session_samples(marker_stream, start, stop)
            markers = [
                {"label": label[0], "seconds": float(timestamp)}
                for label, timestamp in zip(labels, times, strict=True)
                if label and label[0] and label[0] not in RECORDING_MARKERS
            ]
    streams = []
    for index, stream in enumerate(session["streams"]):
        if (
            stream.get("video_format")
            or stream.get("channel_format") == "string"
            or stream["type"].lower() in {"marker", "markers"}
        ):
            continue
        input_channels = None
        if xdf:
            data = recorded[stream["uid"]]
            input_channels = _input_channel_count(data)
            values, times = session_samples(data, start, stop)
            if isinstance(values, list):
                continue
            labels = _xdf_channels(data)
        else:
            path = directory / f"stream_{index:02d}.jsonl"
            if not path.is_file() or path.resolve().parent != directory:
                continue
            rows = list(legacy_samples(path))
            if not rows:
                continue
            values, times = (np.asarray(column, dtype=float) for column in zip(*rows, strict=True))
            labels = _legacy_channels(directory, index)
        if not len(times):
            if input_channels is None:
                continue
            values = np.empty((0, input_channels))
        if values.ndim != 2 or len(values) != len(times):
            raise ValueError("Invalid metric sample dimensions")
        if input_channels is not None and values.shape[1] != input_channels:
            raise ValueError("Invalid raw input event dimensions")
        in_session = (times >= 0) & (times <= duration)
        order = np.flatnonzero(in_session)
        order = order[np.argsort(times[order], kind="stable")]
        values, times = values[order], times[order]
        rate = stream.get("nominal_srate") or 0
        input_details = {}
        if input_channels is not None:
            input_details["input_window_seconds"] = window
            if include_key_presses:
                input_details["key_press_points"] = _event_points(times, values[:, 0])
            if include_input_events:
                event_series = [
                    ("Raw key presses", "count", values[:, 0]),
                    ("Raw mouse clicks", "count", values[:, 1]),
                    ("Raw mouse releases", "count", values[:, 4] == -1),
                    ("Raw pointer movement", "px", values[:, 2]),
                ]
                if input_channels > KEY_RELEASE_CHANNEL:
                    event_series.append(
                        ("Raw key releases", "count", values[:, KEY_RELEASE_CHANNEL])
                    )
                input_details["raw_input_channels"] = [
                    {
                        "index": index,
                        "label": label,
                        "unit": unit,
                        "points": _event_points(times, series),
                        "event_plot": True,
                    }
                    for index, (label, unit, series) in enumerate(
                        event_series, start=RAW_INPUT_TRACK_START
                    )
                ]
            times, values = _input_totals(times, values, duration, window)
            rate = 1 / window
        channels = []
        for channel, series in enumerate(values.T):
            label, unit = labels[channel] if channel < len(labels) else ("", "")
            points = _plot_points(times, series, rate)
            if points:
                channels.append(
                    {
                        "index": channel,
                        "label": label or f"Channel {channel + 1}",
                        "unit": unit or "",
                        "points": points,
                    }
                )
        if channels:
            streams.append(
                {
                    "uid": stream["uid"],
                    "name": stream["name"],
                    "type": stream["type"],
                    "nominal_srate": rate,
                    **input_details,
                    "channels": channels,
                }
            )
    return {"duration_seconds": duration, "streams": streams, "markers": markers}
