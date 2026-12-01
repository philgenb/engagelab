"""Publish individual keyboard and pointer events over LSL."""

import logging
import math
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from threading import Event, Lock, Thread
from uuid import uuid4

from ..lsl import load_lsl

INPUT_EVENT_SCHEMA = "engagelab.input-events.v2"
KEY_RELEASE_CHANNEL = 5
CHANNELS = (
    ("key_presses", "count"),
    ("mouse_clicks", "count"),
    ("mouse_distance_px", "px"),
    ("mouse_button", "code"),
    ("mouse_button_state", "state"),
    ("key_releases", "count"),
    ("keys_held", "count"),
    ("key_hold_seconds", "s"),
)
INPUT_EVENT_CHANNEL_COUNTS = {
    "engagelab.input-events.v1": 5,
    INPUT_EVENT_SCHEMA: len(CHANNELS),
}
MOUSE_BUTTONS = {"left": 1, "right": 2, "middle": 3, "x1": 4, "x2": 5}
SHORTCUT_LABEL = "shortcut"
MODIFIER_KEYS = frozenset({"alt", "cmd", "ctrl", "shift"})
MACOS_INPUT_PERMISSION = (
    "Allow Input Monitoring for the app launching EngageLab in "
    "System Settings > Privacy & Security, then quit and reopen that app."
)


class InputCaptureError(RuntimeError):
    """Report an unavailable input listener or missing permission."""


@dataclass(frozen=True)
class MarkerShortcut:
    """Describe the primary key and modifiers for the session marker."""

    key: str
    modifiers: frozenset[str]


class InputActivity:
    """Timestamp and publish input events, discarding repeated key-downs."""

    def __init__(
        self,
        clock: Callable[[], float],
        publish: Callable,
        *,
        shortcut: MarkerShortcut | None = None,
        on_shortcut: Callable[[], None] | None = None,
    ):
        """Keep a shared clock, outlet, and pointer position for the callbacks."""
        self._clock = clock
        self._publish = publish
        self._lock = Lock()
        self._previous_position: tuple[float, float] | None = None
        self._pressed_keys: dict[object, tuple[float, str | None]] = {}
        self._shortcut = shortcut
        self._on_shortcut = on_shortcut

    @staticmethod
    def _key_identity(key):
        """Prefer the key code over the character, which can change with modifiers."""
        if isinstance(key, Enum):
            return key
        code = getattr(key, "vk", None)
        return key if code is None else code

    @staticmethod
    def _shortcut_key(key) -> str | None:
        """Normalize native key names and printable characters for shortcut matching."""
        name = getattr(key, "name", None)
        if name:
            return name.split("_", 1)[0]
        char = getattr(key, "char", key)
        return char.lower() if isinstance(char, str) else None

    def key_pressed(self, key, injected: bool = False) -> None:
        """Publish the first key-down until that key is released."""
        if key is None:
            return
        identity = self._key_identity(key)
        with self._lock:
            if identity in self._pressed_keys:
                return
            stamp = self._clock()
            name = self._shortcut_key(key) if self._shortcut and not injected else None
            self._pressed_keys[identity] = (stamp, name)
            self._publish([1, 0, 0, 0, 0, 0, len(self._pressed_keys), 0], timestamp=stamp)
            matches_shortcut = (
                self._shortcut
                and self._shortcut.key == name
                and (
                    self._shortcut.modifiers
                    == MODIFIER_KEYS.intersection(held for _, held in self._pressed_keys.values())
                )
            )
        if matches_shortcut and self._on_shortcut:
            self._on_shortcut()

    def key_released(self, key, *_event) -> None:
        """Publish the release and elapsed hold time for a known press."""
        if key is None:
            return
        identity = self._key_identity(key)
        with self._lock:
            pressed = self._pressed_keys.pop(identity, None)
            if pressed is None:
                return
            stamp = self._clock()
            self._publish(
                [0, 0, 0, 0, 0, 1, len(self._pressed_keys), stamp - pressed[0]], timestamp=stamp
            )

    def mouse_clicked(self, _x, _y, button, pressed: bool, *_event) -> None:
        """Publish a timed press or release, with a click count on press only."""
        with self._lock:
            stamp = self._clock()
            code = MOUSE_BUTTONS.get(getattr(button, "name", button), -1)
            self._publish(
                [0, int(pressed), 0, code, 1 if pressed else -1, 0, 0, 0], timestamp=stamp
            )

    def mouse_moved(self, x: float, y: float, *_event) -> None:
        """Publish the distance from the immediately preceding pointer position."""
        with self._lock:
            stamp = self._clock()
            if self._previous_position is not None:
                previous_x, previous_y = self._previous_position
                distance = math.hypot(x - previous_x, y - previous_y)
                if distance:
                    self._publish([0, 0, distance, 0, 0, 0, 0, 0], timestamp=stamp)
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
    desc.append_child_value("keyboard_state_reference", "after_key_event")
    channels = desc.append_child("channels")
    for label, unit in CHANNELS:
        channel = channels.append_child("channel")
        channel.append_child_value("label", label)
        channel.append_child_value("unit", unit)
    return info


def run_input_activity(
    stop: Event,
    ready: Callable | None = None,
    *,
    shortcut: MarkerShortcut | None = None,
    on_shortcut: Callable[[], None] | None = None,
) -> None:
    """Run the input listeners and outlet until stopped or a listener exits."""
    keyboard, mouse = capture_dependencies()
    lsl = load_lsl()
    outlet = lsl.StreamOutlet(create_stream_info(lsl), chunk_size=1, max_buffered=60)
    activity = InputActivity(
        lsl.local_clock, outlet.push_sample, shortcut=shortcut, on_shortcut=on_shortcut
    )
    listeners = (
        keyboard.Listener(on_press=activity.key_pressed, on_release=activity.key_released),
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
