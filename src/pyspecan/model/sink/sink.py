
import math

import numpy as np

from ...obj import Frequency
from .. import logger


class SinkConfig:
    Fs = 1
    cf = 0

def args_sink(parser):
    parser.add_argument("-fs", "--Fs", default=None, type="frequency", help=f"sample rate (default {SinkConfig.Fs})")
    parser.add_argument("-cf", "--cf", default=None, type="frequency", help=f"center frequency (default {SinkConfig.cf})")

class Sink:
    SEEKABLE = False # can jump around in the stream (files)
    RADIO = False    # a radio: status() says what it shows, a device can be chosen, claimed and tuned
    __slots__ = (
        "log", "model",
        "_samples", "_cf", "_Fs", "asked", "contiguous", "block_index", "block_time"
    )
    def __init__(self, model, **kwargs):
        self.log = logger.new(f"model.{type(self).__name__}")
        self.model = model
        self.contiguous = True # the last block read follows the one before it, nothing lost or skipped in between
        self.block_index = None # the stream index of the last block's first sample (None: not known)
        self.block_time = None  # its time [s, wall clock or a file's own], None when not known
        # what the user gave (a command line option left out arrives as None), as against the defaults: a radio is asked
        # for the first and keeps its own of the second, a file's own metadata does not override the first
        cf, Fs = kwargs.get("cf"), kwargs.get("Fs")
        self.asked = {"Fs": Fs is not None, "cf": cf is not None}
        self._cf: Frequency = Frequency.get(SinkConfig.cf if cf is None else cf)
        self._Fs: Frequency = self._valid_fs(Frequency.get(SinkConfig.Fs if Fs is None else Fs))
        self._samples = np.empty((), dtype=np.complex64)

    def reset(self):
        self._samples = np.empty(self.model.get_block_size(), dtype=np.complex64)

    @property
    def samples(self):
        """The last block read, read-only: what plots and views get is the sink's own array"""
        view = self._samples.view()
        view.flags.writeable = False
        return view

    def adopt(self, fs=None, cf=None):
        """Take the rate / center the source reports as the sink's (what it gave back, not what was asked: `asked` is
        left as it is). For the sinks' own use"""
        if fs is not None:
            self._Fs = self._valid_fs(Frequency.get(fs))
        if cf is not None:
            self._cf = Frequency.get(cf)

    def deliver(self, samples):
        """The block read, for the sink's own use"""
        self._samples = samples

    def show(self, ind=0):
        raise NotImplementedError()

    def close(self):
        """Let go of the source (a device); nothing to do by default"""

    def sweep(self, freqs, count: int):
        """A radio retuned to each of `freqs` for `count` samples: [(frequency, samples)]"""
        raise NotImplementedError(f"{type(self).__name__} is not a radio")

    def status(self) -> dict | None:
        """What the views show about the source of live samples (None: a file)"""
        return None

    def stream_status(self) -> dict | None:
        """A network stream's state, every frame (None: not a stream): who sends, the rate samples arrive at"""
        return None

    def measured_rate(self) -> float | None:
        """The rate samples arrive at, when the source measures it (a network stream), None otherwise or not yet"""
        return None

    def live_status(self) -> dict | None:
        """The part of status() that changes block to block, cheap enough for every frame (None: a file)"""
        return None

    def take_retuned(self) -> bool:
        """Did the source change its tuning by itself"""
        return False

    def ready(self) -> bool:
        """Can samples be read, e.g. a file is selected or a device is open"""
        raise NotImplementedError()

    @staticmethod
    def _valid_fs(fs: Frequency) -> Frequency:
        """A sample rate has to be a positive number, everything (times, RBW, block sizes) divides by it"""
        if not math.isfinite(fs.raw) or fs.raw <= 0:
            raise ValueError(f"sample rate must be greater than 0, got {fs}")
        return fs

    def set_fs(self, fs):
        self.log.debug("set_fs(%s)", fs)
        if isinstance(fs, str):
            fs = Frequency.get(fs).raw
        self._valid_fs(Frequency.get(fs))
        fs = self._set_fs(fs)
        self._Fs = Frequency.get(fs)
        self.asked["Fs"] = True
    def get_fs(self):
        return self._Fs
    def set_cf(self, cf):
        self.log.debug("set_cf(%s)", cf)
        if isinstance(cf, str):
            cf = Frequency.get(cf).raw
        cf = self._set_cf(cf)
        self._cf = Frequency.get(cf)
        self.asked["cf"] = True

    def get_cf(self):
        return self._cf

    # --- Defined in child classes --- #
    def _set_fs(self, fs):
        raise NotImplementedError()
    def _set_cf(self, cf):
        raise NotImplementedError()
