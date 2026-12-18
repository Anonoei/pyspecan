
import math

import numpy as np
from pysdrlib import units

from .. import logger


class SinkConfig:
    Fs = 1
    cf = 0

def args_sink(parser):
    parser.add_argument("-fs", "--Fs", default=None, type="frequency", help=f"sample rate (default {SinkConfig.Fs})")
    parser.add_argument("-cf", "--cf", default=None, type="frequency", help=f"center frequency (default {SinkConfig.cf})")

class Sink:
    channel = 0      # the receive channel shown (a radio with several: SinkLive.channel)
    SEEKABLE = False # can jump around in the stream (files)
    RADIO = False    # a radio: status() says what it shows, a device can be chosen, claimed and tuned
    __slots__ = (
        "log", "model",
        "_samples", "_samples_b", "gain_offset_b", "_cf", "_Fs", "asked", "contiguous", "block_index", "block_time"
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
        self._cf: float = units.parse_hz(SinkConfig.cf if cf is None else cf)
        self._Fs: float = self._valid_fs(units.parse_hz(SinkConfig.Fs if Fs is None else Fs))
        self._samples = np.empty((), dtype=np.complex64)
        self._samples_b = None # a second channel received at the same instants as `samples`, for sinks that have one
        self.gain_offset_b = None # dB to add to the second channel's levels to put them on the first's scale (its gain, less the first's)

    def reset(self):
        self._samples = np.empty(self.model.get_block_size(), dtype=np.complex64)

    def resume(self):
        """Playback starts again after a pause: a live sink forgets what was lost while nobody was reading"""

    def idle(self) -> bool:
        """Nobody is looking: give up what the device holds (a radio's control or its stream). True when something was given up"""
        return False

    def wake(self):
        """Somebody is looking again: take back what `idle` gave up. A radio somebody else took in the meantime raises"""

    @property
    def samples(self):
        """The last block read, read-only: what plots and views get is the sink's own array"""
        view = self._samples.view()
        view.flags.writeable = False
        return view

    @property
    def samples_b(self):
        """The second channel's last block (read-only), None when the source has one channel"""
        if self._samples_b is None:
            return None
        view = self._samples_b.view()
        view.flags.writeable = False
        return view

    def adopt(self, fs=None, cf=None):
        """Take the rate / center the source reports as the sink's (what it gave back, not what was asked: `asked` is
        left as it is). For the sinks' own use"""
        if fs is not None:
            self._Fs = self._valid_fs(units.parse_hz(fs))
        if cf is not None:
            self._cf = units.parse_hz(cf)

    def deliver(self, samples, second=None):
        """The block read (and the second channel's, read at the same instants), for the sink's own use"""
        self._samples = samples
        self._samples_b = second

    def next(self, count: int) -> bool:
        """Read the next block of `count` samples, False when there is none"""
        raise NotImplementedError()

    def show(self, ind=0):
        raise NotImplementedError()

    def close(self):
        """Let go of the source (a device); nothing to do by default"""

    def sweep(self, freqs, count: int, offset: float = 0.0, aside: bool = False):
        """A radio retuned to each of `freqs` for `count` samples: [(frequency, samples)]. offset: tune this far above each and
        shift the samples back, so the radio's DC spike is `offset` Hz off the middle of the spectrum, not on it"""
        raise NotImplementedError(f"{type(self).__name__} is not a radio")

    def tune_range(self) -> tuple[float, float] | None:
        """The lowest and highest frequency a radio tunes, None when not known or not a radio"""
        return None

    def front_end(self) -> tuple:
        """What shapes the band the samples arrive through (a radio, its channel and filter; a file): a response measured
        through one (the flatness correction) is not taken out of another"""
        return ()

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

    def level_calibration(self, channel: int | None = None) -> dict | None:
        """What pysdrlib knows of the levels at the antenna: {"offset": dB to add to dBFS for dBm there (None: not known),
        "accuracy": its standard error in dB (None: not known), "max_input_dbm": the strongest input the unit should be
        given (None: not said)}, or None when it knows nothing (a source without a device, or an uncalibrated one).
        channel: another one than the channel shown"""
        dev = getattr(self, "dev", None)
        if dev is None:
            return None
        try:
            ctx = dev.get_rx_context(self.channel if channel is None else channel)
            offset, accuracy = ctx.antenna_level_offset, ctx.level_accuracy
            top = dev.caps.station.get("max_input_dbm")
        except Exception: # a device that can't say is one that has nothing to say
            return None
        if offset is None and top is None:
            return None
        return {"offset": None if offset is None else float(offset), "accuracy": accuracy, "max_input_dbm": top}

    def take_retuned(self) -> bool:
        """Did the source change its tuning by itself"""
        return False

    def take_controls_news(self) -> bool:
        """Did somebody else set a control of the source since last asked"""
        return False

    def take_changed(self) -> bool:
        """Did the source change a setting the views show by itself, not its tuning (a radio's antenna port)"""
        return False

    def ready(self) -> bool:
        """Can samples be read, e.g. a file is selected or a device is open"""
        raise NotImplementedError()

    @staticmethod
    def _valid_fs(fs: float) -> float:
        """A sample rate has to be a positive number, everything (times, RBW, block sizes) divides by it"""
        if not math.isfinite(fs) or fs <= 0:
            raise ValueError(f"sample rate must be greater than 0, got {fs}")
        return fs

    def set_fs(self, fs):
        self.log.debug("set_fs(%s)", fs)
        fs = self._valid_fs(units.parse_hz(fs))
        self._Fs = float(self._set_fs(fs))
        self.asked["Fs"] = True
    def get_fs(self):
        return self._Fs
    def set_cf(self, cf):
        self.log.debug("set_cf(%s)", cf)
        self._cf = float(self._set_cf(units.parse_hz(cf)))
        self.asked["cf"] = True

    def get_cf(self):
        return self._cf

    # --- Defined in child classes --- #
    def _set_fs(self, fs):
        raise NotImplementedError()
    def _set_cf(self, cf):
        raise NotImplementedError()
