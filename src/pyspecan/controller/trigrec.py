"""Record on trigger: the samples around a trigger event written to a SigMF file (through pysdrlib's FileSink)

The controller feeds it every block it reads. It keeps the last `pre` seconds in memory (pysdrlib's `PreRoll`), and when
a trigger fires (a plot with its Trigger on mask, gated or external that found its event, or an external trigger event)
it opens a recording holding them, with a "trigger" annotation at the block that fired, writes the blocks that follow until
`post` seconds have passed with no further trigger, and closes it. Each event makes a file named for its time in the
directory.
"""
import datetime as dt
import pathlib

import numpy as np
from pysdrlib import FileSink, PreRoll


class TriggerRecorder:
    def __init__(self, directory, pre: float = 0.0, post: float = 1.0):
        if pre < 0 or post <= 0:
            raise ValueError("the time before a trigger is 0 or more, the time after it over 0")
        self.dir = pathlib.Path(directory).expanduser()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.pre, self.post = float(pre), float(post)
        self.preroll = PreRoll(self.pre) if self.pre > 0 else None # the last `pre` seconds, None: nothing before
        self.out: FileSink | None = None # while recording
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
        if not fired:
            if self.preroll is not None:
                self.preroll.feed(x, rate=fs, freq=cf)
                if self.preroll.refused:
                    raise ValueError(f"{self.pre:g} s before the trigger: {self.preroll.refused}")
            return ""
        path = str(self.dir / f"trigger-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"[:-3])
        if self.preroll is not None and self.preroll.blocks: # what was held, then the trigger: the block that fired starts there
            sink = self.preroll.start(path, mark="trigger")
        else:
            sink = FileSink(path, scale=True, clip=True, rate=fs, freq=cf, open=True)
            sink.annotate(label="trigger")
        sink.write(np.asarray(x))
        self.out = sink
        self.remaining = self.post * fs
        self.files.append(str(sink.path))
        return f"recording to {sink.path}"

    def close(self) -> str:
        """Finish a recording in progress (its SigMF metadata is written)"""
        out, self.out = self.out, None
        if self.preroll is not None:
            self.preroll.clear()
        if out is None:
            return ""
        out.close()
        return f"recorded {self.files[-1]}"
