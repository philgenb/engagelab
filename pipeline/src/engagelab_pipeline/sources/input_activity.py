"""Publish individual keyboard and pointer events over LSL."""

import logging
import math
import sys
from collections.abc import Callable
from threading import Event, Lock, Thread
from uuid import uuid4

from ..lsl import load_lsl

INPUT_EVENT_SCHEMA = "engagelab.input-events.v1"
CHANNELS = (
    ("key_presses", "count"),
    ("mouse_clicks", "count"),
    ("mouse_distance_px", "px"),
    ("mouse_button", "code"),
    ("mouse_button_state", "state"),
)
MOUSE_BUTTONS = {"left": 1, "right": 2, "middle": 3, "x1": 4, "x2": 5}
MACOS_INPUT_PERMISSION = (
    "Allow Input Monitoring for the app launching EngageLab in "
    "System Settings > Privacy & Security, then quit and reopen that app."
)


class InputCaptureError(RuntimeError):
    """Report an unavailable input listener or missing permission."""


class InputActivity:
    """Timestamp and publish events as the input listeners deliver them."""

    def __init__(self, clock: Callable[[], float], publish: Callable):
        """Keep a shared clock, outlet, and pointer position for the callbacks."""
        self._clock = clock
        self._publish = publish
        self._lock = Lock()
        self._previous_position: tuple[float, float] | None = None

    def key_pressed(self, *_event) -> None:
        """Publish a key-down event without retaining the key identity."""
        with self._lock:
            self._publish([1, 0, 0, 0, 0], timestamp=self._clock())

    def mouse_clicked(self, _x, _y, button, pressed: bool, *_event) -> None:
        """Publish a timed press or release, with a click count on press only."""
        with self._lock:
            stamp = self._clock()
            code = MOUSE_BUTTONS.get(getattr(button, "name", button), -1)
            self._publish([0, int(pressed), 0, code, 1 if pressed else -1], timestamp=stamp)

    def mouse_moved(self, x: float, y: float, *_event) -> None:
        """Publish the distance from the immediately preceding pointer position."""
        with self._lock:
            stamp = self._clock()
            if self._previous_position is not None:
                previous_x, previous_y = self._previous_position
                distance = math.hypot(x - previous_x, y - previous_y)
                if distance:
                    self._publish([0, 0, distance, 0, 0], timestamp=stamp)
            self._previous_position = (x, y)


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
    """Describe the irregular input event stream and mouse button codes."""
    info = lsl.StreamInfo(
        "Input Activity",
        "Input",
        len(CHANNELS),
        0,
        "double64",
        f"engagelab-input-{uuid4().hex}",
    )
    desc = info.desc()
    desc.append_child_value("synthetic", "false")
    desc.append_child_value("schema", INPUT_EVENT_SCHEMA)
    desc.append_child_value("timestamp_reference", "input_callback")
    desc.append_child_value(
        "mouse_button_codes", "0=none,-1=other,1=left,2=right,3=middle,4=x1,5=x2"
    )
    desc.append_child_value("mouse_button_states", "0=none,1=press,-1=release")
    channels = desc.append_child("channels")
    for label, unit in CHANNELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return info


def run_input_activity(stop: Event, ready: Callable | None = None) -> None:
    """Run the input listeners and outlet until stopped or a listener exits."""
    keyboard, mouse = capture_dependencies()
    lsl = load_lsl()
    outlet = lsl.StreamOutlet(create_stream_info(lsl), chunk_size=1, max_buffered=60)
    activity = InputActivity(lsl.local_clock, outlet.push_sample)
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
        print("Publishing Input Activity. Press Ctrl+C to stop.", flush=True)
        if ready:
            ready(outlet.get_info().uid())
        while not stop.wait(0.05):
            if not all(listener.is_alive() for listener in started):
                guidance = (
                    MACOS_INPUT_PERMISSION
                    if sys.platform == "darwin"
                    else "Check input permissions and restart the publisher."
                )
                raise InputCaptureError(f"An input listener stopped. {guidance}")
    finally:
        for logger in loggers:
            logger.removeFilter(_keep_listener_log)
        for listener in started:
            listener.stop()
        # Use the base Thread method so callback errors do not interrupt listener cleanup.
        for listener in started:
            Thread.join(listener, timeout=1.0)
