"""Run local publisher templates for the lifetime of a recording."""

import threading
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import contextmanager

Publisher = Callable[[threading.Event, Callable[[str | tuple[str, ...]], None]], None]


@contextmanager
def managed_publisher(publish: Publisher):
    """Wait for the publisher's LSL outlets and stop it on session cleanup."""
    stop = threading.Event()
    ready: Future[str | tuple[str, ...]] = Future()
    finished: Future[None] = Future()

    def run() -> None:
        try:
            publish(stop, ready.set_result)
            if not ready.done():
                raise RuntimeError("Publisher exited before creating its outlet")
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
            finished.set_exception(exc)
        else:
            finished.set_result(None)

    thread = threading.Thread(target=run, name="engagelab-publisher", daemon=True)
    thread.start()
    try:
        try:
            uid = ready.result(timeout=15)
        except TimeoutError as exc:
            raise RuntimeError("Timed out while starting a local publisher") from exc
        uids = (uid,) if isinstance(uid, str) else uid
        yield uids, finished
    finally:
        stop.set()
        thread.join(timeout=3)
