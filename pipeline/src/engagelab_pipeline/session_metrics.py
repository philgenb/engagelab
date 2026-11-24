"""Extract numeric channels on the same session timeline as recorded video."""

from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from .storage import legacy_samples
from .xdf import load_recording, session_samples

MAX_POINTS = 2400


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


def load_session_metrics(directory: Path, session: dict) -> dict:
    """Return plottable numeric samples from XDF or older JSON Lines sessions."""
    directory = directory.resolve()
    duration = session.get("duration_seconds") or 0
    xdf = session.get("recording_format") == "xdf"
    if xdf:
        recorded, start, stop = load_recording(directory, session)
        duration = stop - start
    streams = []
    for index, stream in enumerate(session["streams"]):
        if (
            stream.get("video_format")
            or stream.get("channel_format") == "string"
            or stream["type"].lower() in {"marker", "markers"}
        ):
            continue
        if xdf:
            data = recorded[stream["uid"]]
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
            continue
        if values.ndim != 2 or len(values) != len(times):
            raise ValueError("Invalid metric sample dimensions")
        in_session = (times >= 0) & (times <= duration)
        order = np.flatnonzero(in_session)
        order = order[np.argsort(times[order], kind="stable")]
        values, times = values[order], times[order]
        rate = stream.get("nominal_srate") or 0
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
                    "channels": channels,
                }
            )
    return {"duration_seconds": duration, "streams": streams}
