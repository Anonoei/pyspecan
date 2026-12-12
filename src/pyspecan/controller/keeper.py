"""The last few seconds of samples, kept in memory so an event can be saved after it happened (`--keep SECONDS`)

The controller feeds it every block shown. A block that does not follow the one before (samples were lost or skipped, the
radio was retuned) starts it over, so what is saved has no splice in it. `save` writes what it holds as a SigMF recording
through pysdrlib's FileSink.
"""
import pathlib
from collections import deque
from typing import NamedTuple

import numpy as np

MAX_HELD = 64 * 1024 * 1024 # samples held in memory (512 MB of complex64)


class Snapshot(NamedTuple):
    """What was held: its blocks, the rate and the center frequency"""
    blocks: list
    fs: float
    cf: float

    @property
    def seconds(self) -> float:
        return sum(len(b) for b in self.blocks) / self.fs


class Keeper:
    def __init__(self, seconds: float):
        if seconds <= 0:
            raise ValueError("the time to keep is over 0 seconds")
        self.seconds = float(seconds)
        self.ring: deque[np.ndarray] = deque()
        self.held = 0
        self.fs = 0.0
        self.cf = 0.0
        self.refused = "" # why it holds nothing now (the rate is too high for the time asked), "" while it keeps

    def feed(self, x: np.ndarray, fs: float, cf: float, contiguous: bool = True):
        """Take the block shown. Over MAX_HELD samples for the time asked it holds nothing and says why in `refused`, until the
        rate is lower again. Returns True when `refused` changed"""
        n = len(x)
        if not n:
            return False
        refused = "" if self.seconds * fs <= MAX_HELD else (
            f"{self.seconds:g} s at {fs:g} S/s is more than {MAX_HELD // 1_000_000} million samples to hold: keep less time or use a lower rate")
        changed = refused != self.refused
        self.refused = refused
        if refused:
            self.ring.clear()
            self.held = 0
            return changed
        if not contiguous or fs != self.fs or cf != self.cf:
            self.ring.clear()
            self.held = 0
        self.fs, self.cf = fs, cf
        self.ring.append(np.array(x, copy=True))
        self.held += n
        while len(self.ring) > 1 and self.held - len(self.ring[0]) >= self.seconds * fs:
            self.held -= len(self.ring.popleft())
        return changed

    def held_seconds(self) -> float:
        return self.held / self.fs if self.fs else 0.0

    def snapshot(self) -> Snapshot:
        """What is held, to write later without holding anything up: (blocks, rate, center)"""
        if self.refused:
            raise ValueError(f"nothing is kept: {self.refused}")
        if not self.ring:
            raise ValueError("nothing is kept yet: play first")
        return Snapshot(list(self.ring), self.fs, self.cf)

    @staticmethod
    def write(snapshot, path, note: str | None = None) -> str:
        """Write a `snapshot` to `path`: a SigMF recording, or the samples in the format its extension names with their SigMF
        metadata beside them (cap.cu8 and cap.cu8.sigmf-meta). Returns the path of the samples"""
        from pysdrlib import FileSink
        path = str(pathlib.Path(path).expanduser())
        sink = FileSink(path, scale=True, clip=True, rate=snapshot.fs, freq=snapshot.cf,
                        description=note or f"the last {snapshot.seconds:.1f} s kept by pyspecan")
        sink.open()
        try:
            for block in snapshot.blocks:
                sink.write(block)
        finally:
            sink.close()
        return str(sink.path)
