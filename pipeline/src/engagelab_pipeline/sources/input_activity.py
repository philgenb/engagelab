"""Publish one-second summaries of keyboard and pointer activity over LSL."""

import logging
import math
import sys
from collections.abc import Callable
from threading import Event, Lock, Thread
from uuid import uuid4

from ..lsl import load_lsl

WINDOW_SECONDS = 1.0
CHANNELS = (
    ("key_presses", "count"),
    ("mouse_clicks", "count"),
    ("mouse_distance_px", "px"),
)
MACOS_INPUT_PERMISSION = (
    "Allow Input Monitoring for the app launching EngageLab in "
    "System Settings > Privacy & Security, then quit and reopen that app."
)


class InputCaptureError(RuntimeError):
    """Report an unavailable input listener or missing permission."""


class InputActivity:
    """Accumulate counts and pointer distance in fixed LSL clock windows."""

    def __init__(self, clock: Callable[[], float]):
        """Start the first window and initialize the shared listener state."""
        self._clock = clock
        self._lock = Lock()
        self._window_end = clock() + WINDOW_SECONDS
        self._completed: list[tuple[float, list[float]]] = []
        self._key_presses = 0
        self._mouse_clicks = 0
        self._mouse_distance = 0.0
        self._previous_position: tuple[float, float] | None = None

    def _advance(self, now: float) -> None:
        """Finish elapsed windows before adding an event to the current window."""
        while now >= self._window_end:
            sample = [float(self._key_presses), float(self._mouse_clicks), self._mouse_distance]
            self._completed.append((self._window_end, sample))
            self._window_end += WINDOW_SECONDS
            self._key_presses = 0
            self._mouse_clicks = 0
            self._mouse_distance = 0.0

    def key_pressed(self, *_event) -> None:
        """Count a key-down event without retaining the key identity."""
        with self._lock:
            self._advance(self._clock())
            self._key_presses += 1

    def mouse_clicked(self, _x, _y, _button, pressed: bool, *_event) -> None:
        """Count each button press once."""
        if pressed:
            with self._lock:
                self._advance(self._clock())
                self._mouse_clicks += 1

    def mouse_moved(self, x: float, y: float, *_event) -> None:
        """Add the distance from the immediately preceding pointer position."""
        with self._lock:
            self._advance(self._clock())
            if self._previous_position is not None:
                previous_x, previous_y = self._previous_position
                self._mouse_distance += math.hypot(x - previous_x, y - previous_y)
            self._previous_position = (x, y)

    def drain(self) -> list[tuple[float, list[float]]]:
        """Return completed windows with their end timestamps, including idle windows."""
        with self._lock:
            self._advance(self._clock())
            completed = self._completed
            self._completed = []
            return completed


def capture_dependencies():
    """Load the optional native listeners and check macOS Input Monitoring access."""
    try:
        from pynput import keyboard, mouse

        if sys.platform == "darwin":
            from Quartz import CGPreflightListenEventAccess, CGRequestListenEventAccess

            if not CGPreflightListenEventAccess() and not CGRequestListenEventAccess():
                raise InputCaptureError(MACOS_INPUT_PERMISSION)
    except ImportError as exc:
        raise InputCaptureError(
            "Could not load input listeners. Install with pip install -e '.[input]' "
            f"and run from a supported graphical desktop session. Details: {exc}"
        ) from exc

    return keyboard, mouse


def _keep_listener_log(record: logging.LogRecord) -> bool:
    """Skip pynput's Accessibility warning after the Input Monitoring check succeeds."""
    return record.levelno != logging.WARNING or record.getMessage() != (
        "This process is not trusted! Input event monitoring will not "
        "be possible until it is added to accessibility clients."
    )


def create_stream_info(lsl):
    """Describe the measured channels and the trailing one-second window."""
    info = lsl.StreamInfo(
        "Input Activity",
        "Input",
        len(CHANNELS),
        1 / WINDOW_SECONDS,
        "double64",
        f"engagelab-input-{uuid4().hex}",
    )
    desc = info.desc()
    desc.append_child_value("synthetic", "false")
    desc.append_child_value("aggregation_window_seconds", str(WINDOW_SECONDS))
    desc.append_child_value("timestamp_reference", "window_end")
    channels = desc.append_child("channels")
    for label, unit in CHANNELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return info


def run_input_activity(stop: Event) -> None:
    """Publish completed input windows until stopped or a listener exits."""
    keyboard, mouse = capture_dependencies()
    lsl = load_lsl()
    activity = InputActivity(lsl.local_clock)
    listeners = (
        keyboard.Listener(on_press=activity.key_pressed),
        mouse.Listener(on_move=activity.mouse_moved, on_click=activity.mouse_clicked),
    )
    loggers = ()
    if sys.platform == "darwin":
        loggers = (
            logging.getLogger("pynput.keyboard.Listener"),
            logging.getLogger("pynput.mouse.Listener"),
        )
    for logger in loggers:
        logger.addFilter(_keep_listener_log)
    started = []
    try:
        for listener in listeners:
            listener.start()
            started.append(listener)
        outlet = lsl.StreamOutlet(create_stream_info(lsl))
        print("Publishing Input Activity. Press Ctrl+C to stop.", flush=True)
        while not stop.wait(0.05):
            if not all(listener.is_alive() for listener in started):
                guidance = (
                    MACOS_INPUT_PERMISSION
                    if sys.platform == "darwin"
                    else "Check input permissions and restart the publisher."
                )
                raise InputCaptureError(f"An input listener stopped. {guidance}")
            for window_end, sample in activity.drain():
                outlet.push_sample(sample, timestamp=window_end)
    finally:
        for logger in loggers:
            logger.removeFilter(_keep_listener_log)
        for listener in started:
            listener.stop()
        # Use the base Thread method so callback errors do not interrupt listener cleanup.
        for listener in started:
            Thread.join(listener, timeout=1.0)
