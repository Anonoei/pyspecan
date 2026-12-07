"""Record on trigger: the samples around a trigger event written to a SigMF file (through pysdrlib's FileSink)

The controller feeds it every block it reads. It keeps the last `pre` seconds in memory, and when a trigger fires (a plot
with its Trigger on mask, gated or external that found its event, or an external trigger event) it opens a recording
holding them, writes the blocks that follow until `post` seconds have passed with no further trigger, and closes it.
Each event makes a file named for its time in the directory.
"""
import datetime as dt
import pathlib
from collections import deque

import numpy as np

MAX_PRE = 64 * 1024 * 1024 # samples held in memory

class TriggerRecorder:
    def __init__(self, directory, pre: float = 0.0, post: float = 1.0):
        if pre < 0 or post <= 0:
            raise ValueError("the time before a trigger is 0 or more, the time after it over 0")
        self.dir = pathlib.Path(directory).expanduser()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pre, self.post = float(pre), float(post)
        self.ring: deque[np.ndarray] = deque()
        self.held = 0                  # samples in the ring
        self.out = None                # the FileSink while recording
        self.remaining = 0.0           # samples still to write after the last trigger
        self.files: list[str] = []     # what was written, newest last
        self.fs = 0.0

    def feed(self, x: np.ndarray, fs: float, cf: float, fired: bool) -> str:
        """Take a block, and say what happened: "" nothing, "recording to <path>" at a trigger, "recorded <path>" when it ends"""
        n = len(x)
        if not n:
            return ""
        self.fs = fs
        if self.out is not None:
            self.out.write(np.asarray(x))
            self.remaining = self.post * fs if fired else self.remaining - n
            if self.remaining <= 0:
                return self.close()
            return ""
        if self.pre * fs > MAX_PRE:
            raise ValueError(f"{self.pre:g} s before the trigger at {fs:g} Hz is more than {MAX_PRE // 1_000_000} million samples to hold")
        self.ring.append(np.array(x, copy=True))
        self.held += n
        while self.ring and self.held - len(self.ring[0]) >= self.pre * fs and len(self.ring) > 1:
            self.held -= len(self.ring.popleft())
        if not fired:
            return ""
        from pysdrlib import FileSink
        path = self.dir / f"trigger-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"[:-3]
        sink = FileSink(str(path), sigmf=True, scale=True, clip=True, rate=fs, freq=cf)
        sink.open()
        self.out = sink
        for block in self.ring:
            sink.write(block)
        self.ring.clear()
        self.held = 0
        self.remaining = self.post * fs
        self.files.append(str(sink.path))
        return f"recording to {sink.path}"

    def close(self) -> str:
        """Finish a recording in progress (its SigMF metadata is written)"""
        out, self.out = self.out, None
        self.ring.clear()
        self.held = 0
        if out is None:
            return ""
        out.close()
        return f"recorded {self.files[-1]}"
