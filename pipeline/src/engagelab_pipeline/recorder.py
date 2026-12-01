"""Record selected LSL streams without discarding their original timestamps."""

import copy
import json
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass
from typing import IO

from .live_stream import LiveStream
from .lsl import describe, load_lsl
from .sources.facial_expressions import EXPRESSION_SCHEMA
from .sources.head_tracking import HEAD_TRACKING_SCHEMA
from .sources.managed import Publisher, managed_publisher
from .sources.rppg import RPPG_SCHEMA
from .sources.video_control import VideoCaptureError, VideoClient
from .storage import SessionStore, utc_now
from .xdf import (
    ACTIVE_PHASE_MARKERS,
    PHASE_MARKERS,
    RECORDING_MARKERS,
    LabRecorder,
    XDFUnavailable,
    load_recording,
    session_samples,
)


class RecordingConflict(RuntimeError):
    """Report a request that conflicts with the current recording state."""

    pass


def append_json(file: IO[str], value: dict) -> None:
    """Append and flush a JSON Lines record, rejecting non-finite values."""
    file.write(json.dumps(value, allow_nan=False, separators=(",", ":")) + "\n")
    file.flush()


@dataclass
class Source:
    """Keep the state of one selected stream in the backend's live monitor.

    The inlet and clock correction support live status. The optional video
    client controls a local publisher. LabRecorder uses separate LSL inlets.
    """

    inlet: object
    metadata: dict
    correction: float
    next_correction: float
    video: VideoClient | None = None
    live: LiveStream | None = None


class Recorder:
    """A single recording coordinator shared by the CLI or one API process."""

    def __init__(self, store: SessionStore):
        """Initialize the coordinator for one active session and its worker thread."""
        self.store = store
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._session: dict | None = None
        self._stop_at: float | None = None
        self._lsl = None
        self._sources: list[Source] = []
        self._markers = None
        self._xdf = None

    def delete_session(self, session_id: str) -> None:
        """Delete a session unless it is recording or still finalizing."""
        # Share the start/stop lock so a recording cannot start while it is being deleted.
        with self._lock:
            session = self.store.get(session_id)
            current = self._session and self._session["id"] == session_id
            if session["status"] == "recording" or (
                current and self._thread and self._thread.is_alive()
            ):
                raise RecordingConflict("Stop the recording before deleting this session")
            self.store.delete(session_id)
            if current:
                self._session = None
                self._sources = []
                self._thread = None
                self._lsl = None
                self._stop_at = None

    def preview(self, session_id: str, stream_index: int) -> bytes:
        """Fetch the latest JPEG from a selected video publisher in the active session.

        The stream index refers to the order in which sources were selected.
        The publisher can return empty bytes before its first preview is ready.
        """
        with self._lock:
            if (
                not self._session
                or self._session["id"] != session_id
                or self._session["status"] != "recording"
            ):
                raise RecordingConflict("This session is not recording")
            if not 0 <= stream_index < len(self._sources):
                raise ValueError("Video source not found")
            source = self._sources[stream_index]
            client = source.video
            if client is None:
                raise ValueError("This source has no live preview")
            last_sample = source.metadata["last_sample_local"]
            if self._lsl.local_clock() - (last_sample or self._session["started_lsl"]) > 5:
                raise VideoCaptureError(f"No video frames received from {source.metadata['name']}")
        return client.preview()

    def snapshot(self, *, include_live: bool = False) -> dict | None:
        """Return session status and optional in-memory previews for active sources."""
        with self._lock:
            session = copy.deepcopy(self._session)
            if session and session["status"] == "recording":
                now = self._lsl.local_clock()
                started_at = session["started_lsl"]
                for stream, source in zip(session["streams"], self._sources, strict=True):
                    last = stream.get("last_sample_local") or started_at
                    if stream.get("video_format") and now - last > 5:
                        stream["video_warning"] = (
                            f"No video frames received from {stream['name']} for more than "
                            "5 seconds. Check the corresponding video source."
                        )
                    if include_live and source.live is not None:
                        stream["live"] = source.live.snapshot(now, started_at)
            return session

    def start(
        self,
        session_id: str,
        stream_uids: list[str],
        *,
        publishers: tuple[Publisher, ...] = (),
    ) -> dict:
        """Start a new session with the selected LSL stream UIDs.

        Open the monitoring inlets, then wait for LabRecorder to subscribe to all
        selected streams and the session marker stream. Publish the start marker
        before asking local video publishers to begin writing their MP4 files.

        Return the initial session status. If setup fails, release the resources
        opened so far and save the session as failed.
        """
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RecordingConflict("Another session is already recording")
            if (not stream_uids and not publishers) or len(stream_uids) != len(set(stream_uids)):
                raise ValueError("Select at least one stream, without duplicates")
            session = self.store.get(session_id)
            if session["status"] != "created":
                raise RecordingConflict("Only a new session can be started")
            lsl = load_lsl()
            resources = ExitStack()
            try:
                managed = [
                    resources.enter_context(managed_publisher(publish)) for publish in publishers
                ]
                stream_uids = [*stream_uids, *(uid for uids, _ in managed for uid in uids)]
                available = {info.uid(): info for info in lsl.resolve_streams(wait_time=1.0)}
                if set(stream_uids) - available.keys():
                    raise ValueError("Selected streams disappeared; refresh the stream list")
                directory = self.store.directory(session_id)
                events = resources.enter_context(
                    (directory / "events.jsonl").open("x", encoding="utf-8")
                )
                sources = []
                required_webcams = set()
                for index, uid in enumerate(stream_uids):
                    inlet = lsl.StreamInlet(available[uid], max_buflen=60, processing_flags=0)
                    resources.callback(inlet.close_stream)
                    inlet.open_stream(timeout=2.0)
                    info = inlet.info(timeout=2.0)
                    if info.channel_format() == lsl.cf_int64:
                        raise XDFUnavailable(
                            f"{info.name()} uses int64, which LabRecorderCLI does not support. "
                            "Restart the updated screen/webcam publisher, "
                            "or publish int32/double64."
                        )
                    correction = inlet.time_correction(timeout=2.0)
                    filename = "recording.xdf"
                    metadata = {
                        **describe(info),
                        "data_file": filename,
                        "metadata_file": f"stream_{index:02d}.xml",
                        "sample_count": 0,
                        "status": "recording",
                        "last_sample_local": None,
                    }
                    (directory / metadata["metadata_file"]).write_text(
                        info.as_xml(), encoding="utf-8"
                    )
                    now = lsl.local_clock()
                    video = VideoClient.from_info(info)
                    desc = info.desc()
                    if desc.child_value("schema") in {
                        HEAD_TRACKING_SCHEMA,
                        RPPG_SCHEMA,
                        EXPRESSION_SCHEMA,
                    }:
                        required_webcams.add(desc.child_value("webcam_source_id"))
                    sources.append(
                        Source(
                            inlet,
                            metadata,
                            correction,
                            now + 5.0,
                            video,
                            LiveStream(info, video=video is not None, string_format=lsl.cf_string),
                        )
                    )
                if required_webcams - {
                    source.metadata["source_id"] for source in sources if source.video
                }:
                    raise ValueError("Select the matching Webcam stream for webcam-derived signals")
                marker_source = f"engagelab-session-{session_id}"
                marker_info = lsl.StreamInfo(
                    "EngageLab session", "Markers", 1, 0, "string", marker_source
                )
                marker_info.desc().append_child_value("session_id", session_id)
                marker_info.desc().append_child_value("session_name", session["name"])
                marker_info.desc().append_child_value("game", session["game"])
                for key in ("participant_id", "game_id", "game_url"):
                    if session.get(key):
                        marker_info.desc().append_child_value(key, session[key])
                marker_info.desc().append_child_value(
                    "video_files",
                    json.dumps(
                        [
                            {
                                "stream_uid": source.metadata["uid"],
                                "file": f"stream_{index:02d}.mp4",
                                "timing_file": f"stream_{index:02d}.frames.jsonl",
                            }
                            for index, source in enumerate(sources)
                            if source.video
                        ]
                    ),
                )
                self._markers = lsl.StreamOutlet(marker_info)
                self._xdf = LabRecorder(directory / "recording.xdf", directory / "labrecorder.log")
                resources.callback(self._xdf.close)
                self._xdf.start([*stream_uids, self._markers.get_info().uid()], self._markers)
                # Discard pre-session buffering; timestamps define the actual recording boundary.
                for source in sources:
                    source.inlet.flush()
                start = lsl.local_clock()
                session.update(
                    {
                        "status": "recording",
                        "started_at": utc_now(),
                        "started_lsl": start,
                        "streams": [s.metadata for s in sources],
                        "schema_version": 2,
                        "recording_format": "xdf",
                        "xdf_file": "recording.xdf",
                        "session_marker_source_id": marker_source,
                        "timestamp_policy": (
                            "raw LSL timestamps and clock offsets in XDF; "
                            "pyxdf offline clock synchronization"
                        ),
                        "non_finite_values": "preserved in XDF",
                    }
                )
                self._markers.push_sample(["start"], timestamp=start)
                self._session = session
                self._lsl = lsl
                self._sources = sources
                self._stop_at = None
                self._stop.clear()
                for index, source in enumerate(sources):
                    if source.video:
                        # Also stop the source if a start request succeeds but its response is lost.
                        source.metadata.update(
                            video_file=f"stream_{index:02d}.mp4",
                            video_format="mp4",
                            video_timing_file=f"stream_{index:02d}.frames.jsonl",
                            video_status="recording",
                        )
                        resources.callback(self._finish_video, source, session_id, start)
                        source.video.start(session_id, index)
                self.store.save(session)
                append_json(events, {"event": "recording_started", "local_lsl": start})
                self._thread = threading.Thread(
                    target=self._run,
                    args=(sources, events, resources, managed),
                    name="engagelab-recorder",
                    daemon=False,
                )
                self._thread.start()
            except Exception as exc:
                try:
                    resources.close()
                except Exception as cleanup:
                    exc.add_note(f"Recording cleanup failed: {cleanup}")
                self._markers = None
                session.update({"status": "failed", "error": str(exc), "ended_at": utc_now()})
                self._session = session
                self.store.save(session)
                raise
            return copy.deepcopy(session)

    def _finish_video(self, source: Source, session_id: str, start: float) -> None:
        """Stop a publisher and merge its final video status into the stream metadata."""
        if source.metadata.get("video_status") != "recording":
            return
        try:
            result = source.video.stop(session_id)
            # Paths are fixed by the recorder, not accepted from the control response.
            allowed = {
                "video_frame_count",
                "video_first_frame_lsl",
                "video_status",
                "video_error",
            }
            source.metadata.update({key: value for key, value in result.items() if key in allowed})
            first = source.metadata.get("video_first_frame_lsl")
            if first is not None and "video_first_frame_session_seconds" not in source.metadata:
                source.metadata["video_first_frame_session_seconds"] = (
                    first + source.correction - start
                )
            source.metadata.setdefault(
                "video_timing_file",
                source.metadata.get("metadata_file", source.metadata["data_file"]).rsplit(".", 1)[0]
                + ".frames.jsonl",
            )
            if source.metadata["video_status"] == "failed":
                source.metadata.setdefault("video_error", "MP4 recording failed")
        except Exception as exc:
            source.metadata.update(video_status="failed", video_error=str(exc))

    def _collect(self, source: Source) -> int:
        """Read one chunk for live status and return the number of samples pulled.

        Apply the latest inlet clock correction for live counts and keep only
        samples within the session boundaries. LabRecorder writes the raw samples
        and clock offsets independently.
        """
        samples, timestamps = source.inlet.pull_chunk(timeout=0.0, max_samples=1024)
        if not timestamps:
            return 0
        with self._lock:
            start = self._session["started_lsl"]
            cutoff = self._stop_at
        rows = [
            (sample, stamp, stamp + source.correction)
            for sample, stamp in zip(samples, timestamps, strict=True)
            if stamp + source.correction >= start
            and (cutoff is None or stamp + source.correction < cutoff)
        ]
        if rows:
            with self._lock:
                if source.video and "video_first_frame_session_seconds" not in source.metadata:
                    for sample, _stamp, local in rows:
                        if sample[0] == 0:
                            source.metadata["video_first_frame_session_seconds"] = local - start
                            break
                source.metadata["sample_count"] += len(rows)
                source.metadata["last_sample_local"] = rows[-1][2]
                if source.live is not None:
                    source.live.observe([sample for sample, _, _ in rows], self._lsl.local_clock())
        return len(timestamps)

    def _run(self, sources, events, resources, managed) -> None:
        """Monitor incoming samples and finalize the session on stop or failure.

        Refresh clock corrections for live counts while LabRecorder writes XDF.
        During finalization, close the videos and the XDF, then recalculate the
        sample counts using the clock-corrected session window.
        """
        error = None
        try:
            while not self._stop.is_set():
                self._xdf.check()
                for _, finished in managed:
                    if finished.done():
                        finished.result()
                        raise RuntimeError("A local publisher stopped during the recording")
                for source in sources:
                    now = self._lsl.local_clock()
                    if now >= source.next_correction:
                        try:
                            source.correction = source.inlet.time_correction(timeout=0.05)
                        except self._lsl.TimeoutError:
                            append_json(
                                events,
                                {
                                    "event": "clock_correction_timeout",
                                    "stream_uid": source.metadata["uid"],
                                    "local_lsl": now,
                                },
                            )
                        source.next_correction = now + 5.0
                    for _ in range(4):
                        if not self._collect(source):
                            break
                self._stop.wait(0.01)
            # Drain queued samples up to the stop boundary, without following a live stream forever.
            deadline = time.monotonic() + 0.5
            while time.monotonic() < deadline:
                if not sum(self._collect(source) for source in sources):
                    break
        except Exception as exc:
            error = str(exc)
        finally:
            try:
                with self._lock:
                    if self._stop_at is None:
                        self._stop_at = self._lsl.local_clock()
                        self._markers.push_sample(["stop"], timestamp=self._stop_at)
                for source in sources:
                    if source.video:
                        self._finish_video(
                            source, self._session["id"], self._session["started_lsl"]
                        )
                        if source.metadata.get("video_error"):
                            error = source.metadata["video_error"]
                try:
                    self._xdf.close()
                    streams, xdf_start, xdf_stop = load_recording(
                        self.store.directory(self._session["id"]), self._session
                    )
                    with self._lock:
                        for source in sources:
                            _, times = session_samples(
                                streams[source.metadata["uid"]], xdf_start, xdf_stop
                            )
                            source.metadata["sample_count"] = len(times)
                            source.metadata["last_sample_local"] = (
                                float(times[-1] + xdf_start) if len(times) else None
                            )
                        self._session["xdf_started_lsl"] = xdf_start
                        self._session["xdf_ended_lsl"] = xdf_stop
                except Exception as exc:
                    error = str(exc)
                with self._lock:
                    end = self._stop_at or self._lsl.local_clock()
                    for source in sources:
                        source.live = None
                        source.metadata["status"] = "failed" if error else "completed"
                        if not source.metadata["sample_count"]:
                            source.metadata["status"] = "empty"
                    self._session.update(
                        {
                            "status": "failed" if error else "completed",
                            "ended_at": utc_now(),
                            "ended_lsl": end,
                            "duration_seconds": self._session.get("xdf_ended_lsl", end)
                            - self._session.get("xdf_started_lsl", self._session["started_lsl"]),
                        }
                    )
                    if error:
                        self._session["error"] = error
                    append_json(
                        events, {"event": "recording_stopped", "local_lsl": end, "error": error}
                    )
                    self.store.save(self._session)
            finally:
                resources.close()
                self._markers = None

    def mark(self, session_id: str, label: str, *, custom: bool = False) -> dict:
        """Publish an experimenter marker on the session's recorded LSL outlet."""
        if custom:
            label = label.strip()
            if not 1 <= len(label) <= 40 or not label.isprintable():
                raise ValueError("Enter a label with 1 to 40 printable characters")
            if label in PHASE_MARKERS or label in RECORDING_MARKERS:
                raise ValueError("This label is reserved for a built-in marker")
        elif label not in ACTIVE_PHASE_MARKERS:
            raise ValueError("Unknown session marker")
        with self._lock:
            if (
                self._session is None
                or self._session["id"] != session_id
                or self._session["status"] != "recording"
                or self._stop_at is not None
                or self._markers is None
            ):
                raise RecordingConflict("Start a recording before adding markers")
            timestamp = self._lsl.local_clock()
            self._markers.push_sample([label], timestamp=timestamp)
            marker = {"label": label, "seconds": timestamp - self._session["started_lsl"]}
            self._session.setdefault("markers", []).append(marker)
            return marker

    def stop(self) -> dict:
        """Publish the stop marker and wait for the recording worker to finalize.

        Return the final session status. If the join times out, raise RuntimeError
        while the worker continues shutting down.
        """
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                raise RecordingConflict("No recording is running")
            if self._stop_at is None:
                self._stop_at = self._lsl.local_clock()
                self._markers.push_sample(["stop"], timestamp=self._stop_at)
            self._stop.set()
            thread = self._thread
        thread.join(timeout=45.0)
        if thread.is_alive():
            raise RuntimeError("Recorder is still shutting down")
        return self.snapshot()

    def close(self) -> None:
        """Finalize an active recording before the coordinator shuts down."""
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
        if running:
            self.stop()
