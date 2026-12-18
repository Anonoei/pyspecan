"""A line on the terminal saying what a running web or tk view is doing: pysdrlib's `Status`, redrawn in place

    playing  2 MHz @ 100 MHz  18 fps  lag 0.02 s  dropped 0  2 clients

Only on a terminal (stderr is not a file or a pipe), and not for the console view, which draws the terminal itself.
`--no-status` turns it off. Log lines and warnings print above it and it comes back below them.
"""
import time
from collections import deque

from pysdrlib import units
from pysdrlib.status import Status

from .. import settings


class ConsoleLine:
    def __init__(self, ctrl, show=None, stream=None):
        self.ctrl = ctrl
        self._frames: deque[float] = deque()
        self._status = Status(self.line, show, stream)

    def __enter__(self):
        self._status.__enter__()
        return self

    def __exit__(self, *exc):
        return self._status.__exit__(*exc)

    def frame(self):
        """A block was shown"""
        now = time.monotonic()
        self._frames.append(now)
        while self._frames and now - self._frames[0] > settings.console.WINDOW:
            self._frames.popleft()
        self._status.update()

    def update(self):
        """Time passes (paused, waiting): the line still follows"""
        self._status.update()

    def fps(self) -> float:
        now = time.monotonic()
        recent = [t for t in tuple(self._frames) if now - t <= settings.console.WINDOW]
        return (len(recent) - 1) / (recent[-1] - recent[0]) if len(recent) > 1 and recent[-1] > recent[0] else 0.0

    def line(self) -> str:
        c = self.ctrl
        parts = [self.state()]
        sink = c.sink
        try:
            parts.append(f"{units.format(sink.get_fs(), 'Hz')} @ {units.format(sink.get_cf(), 'Hz')}")
        except Exception: # a sink being replaced
            pass
        if c.playing and self.fps():
            parts.append(f"{self.fps():.0f} fps")
        parts += c.console_parts()
        return "  ".join(p for p in parts if p)

    def state(self) -> str:
        c = self.ctrl
        if c.message:
            return c.message
        if not c.playing:
            return "paused"
        if c.idled:
            return "radio released, waiting for a browser"
        return "playing" if c.can_stream() else "waiting for a browser"
