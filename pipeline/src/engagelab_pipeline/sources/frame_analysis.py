"""Run optional frame analysis without waiting in the webcam capture loop."""

import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor


class FrameAnalysis:
    """Keep up to one analysis job and discard frames while it is running."""

    def __init__(self, process: Callable, *, name: str, interval: float):
        self.process = process
        self.name = name
        self.interval = interval
        self.executor: ThreadPoolExecutor | None = None
        self.pending: Future[None] | None = None
        self.next_sample = 0.0

    def start(self):
        """Start the worker with a fresh sampling schedule."""
        self.next_sample = 0.0
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=self.name)

    def stop(self):
        """Finish the last measurement while the recording is still open."""
        if self.executor is not None:
            self.executor.shutdown(wait=True)
            self.executor = None
            self.pending = None

    def submit(self, frame, stamp: float):
        """Submit a captured frame if the worker has capacity."""
        if self.executor is None or stamp < self.next_sample:
            return
        if self.pending is not None and (not self.pending.done() or self.pending.exception()):
            return
        self.next_sample = stamp + self.interval
        self.pending = self.executor.submit(self._run, frame, stamp)

    def _run(self, frame, stamp: float):
        try:
            self.process(frame, stamp)
        except Exception:
            logging.getLogger(__name__).exception("%s stopped processing webcam frames", self.name)
            raise
