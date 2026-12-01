"""Local API for stream discovery and session recording."""

import asyncio
import re
from collections.abc import Callable
from contextlib import asynccontextmanager, suppress
from functools import partial
from pathlib import Path
from threading import Event
from typing import Annotated, Literal
from uuid import UUID

from engagelab_pipeline.lsl import LSLUnavailable, discover
from engagelab_pipeline.recorder import Recorder, RecordingConflict
from engagelab_pipeline.session_metrics import (
    InputEventKind,
    load_raw_input_events,
    load_raw_input_streams,
    load_session_metrics,
)
from engagelab_pipeline.sources.input_activity import (
    SHORTCUT_LABEL,
    InputCaptureError,
    MarkerShortcut,
    run_input_activity,
)
from engagelab_pipeline.sources.managed import Publisher
from engagelab_pipeline.sources.screen import ScreenConfig, run_screen
from engagelab_pipeline.sources.video_control import VideoCaptureError
from engagelab_pipeline.sources.webcam import WebcamConfig, run_webcam
from engagelab_pipeline.storage import SessionStore
from engagelab_pipeline.video_timing import load_video_timing
from engagelab_pipeline.xdf import XDFUnavailable
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field, HttpUrl, field_validator
from starlette.concurrency import run_in_threadpool


class NewSession(BaseModel):
    """Validate the name and optional game for a new session."""

    name: str = Field(min_length=1, max_length=120)
    game: str = Field(default="", max_length=120)
    participant_id: str = Field(default="", max_length=120)
    game_id: str = Field(default="", max_length=120)
    game_url: HttpUrl | None = None
    input_window_seconds: float = Field(default=1, ge=0.1, le=3600)


class ScreenTemplate(BaseModel):
    """Settings for a locally managed screen publisher."""

    monitor: int = 1
    fps: float = 30
    max_width: int = 1280
    crf: int = 23


class WebcamTemplate(BaseModel):
    """Settings for a locally managed webcam publisher."""

    device: int = 0
    fps: float = 30
    width: int = 1280
    height: int = 720
    crf: int = 23
    head_tracking: bool = False
    rppg: bool = False
    facial_expressions: bool = False


class MarkerShortcutTemplate(BaseModel):
    """Validate a key combination captured in the Input Activity settings."""

    key: str
    modifiers: frozenset[Literal["ctrl", "alt", "shift", "cmd"]] = frozenset()

    @field_validator("key")
    @classmethod
    def validate_key(cls, key: str) -> str:
        key = key.lower()
        if re.fullmatch(r"f(?:[1-9]|1[0-9]|20)", key):
            return key
        if len(key) == 1 and key.isprintable() and not key.isspace():
            return key
        raise ValueError("Choose a printable key or F1–F20")


class StartRecording(BaseModel):
    """Select discovered LSL streams and local publisher templates."""

    stream_uids: list[str] = Field(default_factory=list, max_length=32)
    input_activity: bool = False
    input_marker_shortcut: MarkerShortcutTemplate | None = None
    screen: ScreenTemplate | None = None
    webcam: WebcamTemplate | None = None

    def publishers(self, data_dir: Path, on_shortcut: Callable[[], None]) -> tuple[Publisher, ...]:
        """Bind the configured local publishers to the session data directory."""
        publishers: list[Publisher] = []
        if self.input_activity:
            shortcut = self.input_marker_shortcut
            publishers.append(
                partial(
                    run_input_activity,
                    shortcut=MarkerShortcut(shortcut.key, shortcut.modifiers),
                    on_shortcut=on_shortcut,
                )
                if shortcut is not None
                else run_input_activity
            )
        if self.screen:
            screen_config = ScreenConfig(**self.screen.model_dump(), data_dir=data_dir)
            publishers.append(lambda stop, ready: run_screen(stop, screen_config, ready))
        if self.webcam:
            webcam_config = WebcamConfig(**self.webcam.model_dump(), data_dir=data_dir)
            publishers.append(lambda stop, ready: run_webcam(stop, webcam_config, ready))
        return tuple(publishers)


class SessionMarker(BaseModel):
    """Carry the label selected by the experimenter."""

    label: str = Field(min_length=1, max_length=40)
    custom: bool = False


def create_app(data_dir: Path | None = None) -> FastAPI:
    """Build the local API with a session store and one recording coordinator."""
    store = SessionStore(data_dir)
    recorder = Recorder(store)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        """Finalize any active recording during application shutdown."""
        yield
        await run_in_threadpool(recorder.close)

    app = FastAPI(title="EngageLab", version="0.1.0", lifespan=lifespan)
    app.state.recorder = recorder
    app.state.store = store

    @app.get("/api/health")
    def health():
        """Report that the HTTP service is responding."""
        return {"status": "ok"}

    @app.get("/api/streams")
    def streams():
        """List LSL streams currently discoverable by the backend."""
        try:
            return discover()
        except LSLUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.get("/api/sessions")
    def sessions():
        """List saved session metadata, newest first."""
        return store.list()

    @app.post("/api/sessions", status_code=201)
    def create_session(body: NewSession):
        """Create a session record before capture starts."""
        try:
            return store.create(**body.model_dump(mode="json"))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/sessions/{session_id}")
    def session(session_id: UUID):
        """Return the live session state when available, or the stored metadata."""
        try:
            current = recorder.snapshot()
            if current and current["id"] == str(session_id):
                return current
            return store.get(str(session_id))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: UUID):
        """Delete a session and its local files once recording has ended."""
        try:
            recorder.delete_session(str(session_id))
            return {"deleted": str(session_id)}
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc
        except RecordingConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, "Could not delete the session files") from exc

    @app.post("/api/sessions/{session_id}/start")
    def start(session_id: UUID, body: StartRecording):
        """Start recording the selected LSL streams for the given session."""
        session_key = str(session_id)
        shortcut_ready = Event()

        def mark_shortcut() -> None:
            # The input listener also runs while the recorder is still starting its streams.
            if shortcut_ready.is_set():
                with suppress(RecordingConflict):
                    recorder.mark(session_key, SHORTCUT_LABEL, custom=True)

        try:
            if body.input_marker_shortcut is not None and not body.input_activity:
                raise HTTPException(422, "Enable Input Activity to use a marker shortcut")
            publishers = body.publishers(store.root, mark_shortcut)
            if not body.stream_uids and not publishers:
                raise HTTPException(422, "Select at least one source")
            started = recorder.start(session_key, body.stream_uids, publishers=publishers)
            shortcut_ready.set()
            return started
        except HTTPException:
            raise
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc
        except RecordingConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except LSLUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except (VideoCaptureError, InputCaptureError) as exc:
            raise HTTPException(503, str(exc)) from exc
        except XDFUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(503, "Could not connect to all selected LSL streams") from exc

    @app.post("/api/sessions/{session_id}/markers")
    def mark_session(session_id: UUID, body: SessionMarker):
        """Write an experimenter marker into the active XDF recording."""
        try:
            return recorder.mark(str(session_id), body.label, custom=body.custom)
        except RecordingConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/sessions/{session_id}/streams/{stream_index}/preview")
    async def preview(session_id: UUID, stream_index: int, request: Request):
        """Stream successive JPEG previews from an active video source."""
        try:
            initial = await run_in_threadpool(recorder.preview, str(session_id), stream_index)
        except RecordingConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc
        except VideoCaptureError as exc:
            raise HTTPException(503, str(exc)) from exc

        async def frames():
            """Yield multipart JPEG frames until capture ends or the client disconnects."""
            frame = initial
            while not await request.is_disconnected():
                if frame:
                    yield (
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(frame)).encode()
                        + b"\r\n\r\n"
                        + frame
                        + b"\r\n"
                    )
                await asyncio.sleep(0.2)
                try:
                    frame = await run_in_threadpool(recorder.preview, str(session_id), stream_index)
                except (RecordingConflict, ValueError, VideoCaptureError):
                    break

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=frame",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    def saved_video(session_id: UUID, stream_index: int):
        """Resolve a finalized MP4 within the requested session directory."""
        try:
            saved = store.get(str(session_id))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc
        if not 0 <= stream_index < len(saved["streams"]):
            raise HTTPException(404, "Video source not found")
        stream = saved["streams"][stream_index]
        if saved["status"] == "recording":
            raise HTTPException(409, "Stop the recording before opening the MP4")
        directory = store.directory(str(session_id)).resolve()
        path = directory / f"stream_{stream_index:02d}.mp4"
        if (
            stream.get("video_status") != "ready"
            or not path.is_file()
            or path.resolve().parent != directory
        ):
            raise HTTPException(404, "No finalized MP4 is available for this source")
        return saved, directory, path

    @app.get("/api/sessions/{session_id}/streams/{stream_index}/video-timing")
    def video_timing(session_id: UUID, stream_index: int):
        """Return the mapping from session time to MP4 playback time."""
        saved, directory, _ = saved_video(session_id, stream_index)
        try:
            return load_video_timing(directory, stream_index, saved["duration_seconds"])
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/sessions/{session_id}/xdf")
    def recording_xdf(session_id: UUID):
        """Download the XDF recording after the session has stopped."""
        try:
            saved = store.get(str(session_id))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc
        if saved["status"] == "recording":
            raise HTTPException(409, "Stop the recording before downloading the XDF")
        directory = store.directory(str(session_id)).resolve()
        path = directory / "recording.xdf"
        if (
            saved.get("recording_format") != "xdf"
            or not path.is_file()
            or path.resolve().parent != directory
        ):
            raise HTTPException(404, "No XDF recording is available for this session")
        return FileResponse(
            path, media_type="application/octet-stream", filename=f"{session_id}.xdf"
        )

    def saved_analysis_session(session_id: UUID):
        """Resolve a stopped session and its recording directory."""
        try:
            saved = store.get(str(session_id))
        except FileNotFoundError as exc:
            raise HTTPException(404, "Session not found") from exc
        if saved["status"] == "recording":
            raise HTTPException(409, "Stop the recording before viewing its metrics")
        directory = store.directory(str(session_id))
        if directory.resolve().parent != store.root.resolve():
            raise HTTPException(404, "Session not found")
        return saved, directory

    @app.get("/api/sessions/{session_id}/metrics")
    def session_metrics(
        session_id: UUID,
        input_window_seconds: Annotated[float | None, Query(ge=0.1, le=3600)] = None,
        include_key_presses: bool = False,
        include_input_events: bool = False,
    ):
        """Return saved numeric channels on the shared session timeline."""
        saved, directory = saved_analysis_session(session_id)
        try:
            return load_session_metrics(
                directory, saved, input_window_seconds, include_key_presses, include_input_events
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, "Recording data could not be found") from exc
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(422, "Could not read the recorded metrics") from exc

    @app.get("/api/sessions/{session_id}/input-events/streams")
    def input_event_streams(session_id: UUID):
        """List recorded sources with raw input events."""
        saved, directory = saved_analysis_session(session_id)
        try:
            return load_raw_input_streams(directory, saved)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(422, "Could not read the recorded input streams") from exc

    @app.get("/api/sessions/{session_id}/input-events")
    def input_events(
        session_id: UUID,
        stream_uid: Annotated[str, Query(min_length=1, max_length=128)],
        kind: InputEventKind = "all",
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=250)] = 50,
        at_seconds: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
    ):
        """Return timestamped input events without applying aggregation."""
        saved, directory = saved_analysis_session(session_id)
        try:
            return load_raw_input_events(
                directory, saved, stream_uid, kind, offset, limit, at_seconds
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise HTTPException(422, "Could not read the recorded input events") from exc

    @app.get("/api/sessions/{session_id}/streams/{stream_index}/video")
    def video(session_id: UUID, stream_index: int, download: bool = False):
        """Serve a finalized MP4 for playback or download."""
        _, _, path = saved_video(session_id, stream_index)
        return FileResponse(
            path,
            media_type="video/mp4",
            filename=path.name,
            content_disposition_type="attachment" if download else "inline",
        )

    @app.get("/api/recording")
    def recording(include_live: bool = False):
        """Return recording status and, on request, the recent live channel previews."""
        return recorder.snapshot(include_live=include_live)

    @app.post("/api/recording/stop")
    def stop():
        """Stop the current recording and return the finalized session metadata."""
        try:
            return recorder.stop()
        except RecordingConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

    return app


app = create_app()
