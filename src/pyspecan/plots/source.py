"""Source: the spectra every plot in a view shares

The model hands the controller one block of samples per tick. Plots slice that
block with a `Stream`, so swept and realtime plots can run side by side and both
see every sample:

    swept     back to back nfft sized frames          (hop = nfft)
    rt        overlapping frames, see Model overlap   (hop = nfft * (1 - overlap))

A stream keeps the samples that did not fill a frame and prepends them to the
next block, so frames stay continuous across ticks. Streams are shared, plots
asking for the same (mode, nfft, window) get the same frames, computed once per tick.
"""
from typing import cast

import numpy as np
from numpy.typing import NDArray

from .. import settings
from ..measure import units, windows
from ..measure.windows import WindowLUT
from ..utils import fft

SWEPT = "swept" # frame mode: back to back frames, hop nfft
RT = "rt"       # frame mode: overlapping frames, see Model overlap
MODES = (SWEPT, RT)

class Stream:
    """Cuts blocks into frames and transforms them, carrying leftover samples between blocks.
    The transform is lazy: a plot that only needs the newest frame (a spectrogram row) pays for one, not for every frame
    of the block, and what is computed is shared by every plot asking this tick. The arrays handed out are read-only"""
    def __init__(self, nfft: int, hop: int, window: str):
        self.nfft = nfft
        self.hop = hop
        self.win = np.asarray(WindowLUT[window](nfft), dtype=np.float32) # float32 keeps the fft complex64
        self.carry = np.empty(0, dtype=np.complex64)
        self.seen = -2        # tick of the last block consumed
        self._buf: np.ndarray | None = None    # the block's samples, and the number of frames in them (k): before the transform
        self._k = 0
        self._powers: dict = {}                 # last -> |X|^2 of the frames (or of the newest), once somebody asked for it
        self._result: np.ndarray | None = None  # all k spectra, once somebody asked for them
        self._last: np.ndarray | None = None    # the newest one, once somebody asked for it
        self._psd: dict = {}                    # (key, last) -> a dB conversion of them, for this block

    def _fft(self, first: int, count: int) -> np.ndarray:
        """The spectra of `count` frames from frame `first`, read where they lie in the block"""
        assert self._buf is not None
        start = first * self.hop
        out = fft.blocks(self._buf[start:start + (count - 1) * self.hop + self.nfft], self.nfft, self.hop, self.win)
        out.setflags(write=False)
        return out

    def advance(self, samples: np.ndarray, seq: int):
        """Take block `seq` in (once): what it completes is transformed when asked for"""
        if seq == self.seen:
            return
        if seq != self.seen + 1: # missed a block, the carried samples are no longer adjacent
            self.carry = self.carry[:0]
        self.seen = seq
        self._result = self._last = None
        self._powers = {}
        self._psd = {}
        buf = np.concatenate((self.carry, samples)) if self.carry.size else np.asarray(samples)
        n = len(buf)
        if n < self.nfft:
            self.carry = buf.copy()
            self._buf, self._k = None, 0
            return
        k = (n - self.nfft) // self.hop + 1
        self._buf, self._k = np.ascontiguousarray(buf), k
        self.carry = buf[k*self.hop:].copy()

    def frames(self, last: bool = False) -> np.ndarray:
        """(k, nfft) centered spectra of the frames the block completed, k may be 0. `last`: only the newest
        (min(k, 1) rows), which costs one transform instead of k"""
        if self._buf is None:
            return np.empty((0, self.nfft), dtype=np.complex64)
        if self._result is not None:
            return self._result[-1:] if last else self._result
        if last:
            if self._last is None:
                self._last = self._fft(self._k - 1, 1)
            return self._last
        self._result = self._fft(0, self._k)
        return self._result

    def power(self, last: bool = False) -> np.ndarray:
        """(k, nfft) |X|^2 of the frames, centered (`last`: only the newest), read-only, shared like the spectra: it is made
        without them when nobody asked for those this block"""
        if self._buf is None:
            return np.empty((0, self.nfft), dtype=np.float32)
        got = self._powers.get(last)
        if got is None:
            if self._result is not None:
                s = self._result[-1:] if last else self._result
                p = s.real * s.real + s.imag * s.imag # type: ignore
            else:
                first, count = (self._k - 1, 1) if last else (0, self._k)
                start = first * self.hop
                p = fft.block_power(self._buf[start:start + (count - 1) * self.hop + self.nfft], self.nfft, self.hop, self.win)
            p.setflags(write=False)
            got = self._powers[last] = p
        return got

    def psd(self, key: tuple, make, last: bool = False) -> np.ndarray:
        """`make(power)` (a dB conversion of |X|^2), computed once for the plots asking with the same `key` this block"""
        got = self._psd.get((key, last))
        if got is None:
            got = self._psd[(key, last)] = make(self.power(last))
            got.setflags(write=False)
        return got

class Source:
    """What plots read from: the model's current block and shared spectra streams"""
    def __init__(self, model):
        self.model = model
        self.seq = 0
        self.playing = True     # the controller says when it is not
        self.continues = False  # a controller that draws again what a plot left unfinished (a sweep's turns), also stopped
        self.epoch = 0 # bumped by reset(): plots keeping their own sample history drop it when it changes
        self._streams: dict[tuple, Stream] = {}
        self._asked = 0     # the largest FFT size a plot asked for this tick
        self.external = False  # an external trigger came in before this block was read (see trigger)
        self._trigger = False
        self.needed_nfft = 0  # and last tick: the model reads blocks long enough for it (see want)
        self._level = None # the source's level calibration, and the tick it was read at
        self._level_seq = -1
        self.analyzer = None # the DSP plots' shared analyzer (plots.dsp.analyzer.analyzer makes it on first use)
        self.flatness = None # the receiver's response across its band (measure.Flatness), taken out where asked (psd's flat)
        self._flat_front: tuple = () # the sink's front_end it was measured through
        # the newest samples of a source that can't be read again (a radio), kept while a plot asks (see want_back)
        self._ring = np.empty(0, dtype=np.complex64)
        self._ring_end = 0      # samples taken in since the start: where the ring ends
        self._ring_seq = -2
        self._ring_tune: tuple = ()
        self._ring_want = 0
        self._ring_idle = 0
        self._ring_starts: list[int] = [] # where its contiguous runs begin: samples are not joined across a gap

    # --- per tick --- #
    def tick(self, contiguous: bool = True):
        """A new block is in the model. `contiguous`: it follows the last one with no samples missing in between or in
        it, else the sequence skips a number, which everything stitching blocks together (streams, the scope, the
        DSP baseband) takes as a missed block"""
        self.seq += 1 if contiguous else 2
        self.external, self._trigger = self._trigger, False
        self.needed_nfft, self._asked = self._asked, 0
        self._streams = {k: s for k, s in self._streams.items() if s.seen >= self.seq - 2}
        if self._ring_want:
            self._ring_idle += 1
            if self._ring_idle > 50: # nobody asked for a while: stop keeping them
                self._ring_want, self._ring, self._ring_seq = 0, np.empty(0, dtype=np.complex64), -2
            else:
                self._ring_take()

    def _peek(self):
        sink = getattr(self.model, "sink", None)
        return getattr(sink, "peek", None) if self.index is not None else None

    def _ring_take(self):
        if self._ring_seq == self.seq:
            return
        x = np.asarray(self.samples)
        tune = (self.fs, self.cf, self.epoch)
        follows = self.seq == self._ring_seq + 1 and tune == self._ring_tune
        same = tune == self._ring_tune and self._ring_seq >= 0 # another tuning: what is kept is of other frequencies
        if not same:
            self._ring_starts = []
        if not follows:
            self._ring_starts.append(self._ring_end)
        buf = np.concatenate((self._ring, x)) if same else np.array(x, dtype=np.complex64)
        most = settings.zoom.RING_BYTES // 8
        self._ring = buf[-most:].copy() if len(buf) > most else buf
        self._ring_end += len(x)
        first = self._ring_end - len(self._ring)
        while len(self._ring_starts) > 1 and self._ring_starts[1] <= first:
            self._ring_starts.pop(0)
        self._ring_seq, self._ring_tune = self.seq, tune

    def want_back(self, count: int):
        """A plot will read up to `count` samples back from a block's end (`back`): a source that can't be read again
        keeps them from now on, and reads blocks long enough to hold them"""
        self._ring_idle = 0
        if self._peek() is None:
            self._ring_want = max(self._ring_want, int(count), 1)
            self._ring_take()
            self.want(min(int(count), settings.zoom.MAX_NFFT))

    def mark(self) -> int | None:
        """Where the current block ends, to read back from later (`back`), None when nothing is kept"""
        if self._peek() is not None:
            return self.index + len(self.samples) # type: ignore
        return self._ring_end if self._ring_want and self._ring_seq == self.seq else None

    def back(self, count: int, mark: int | None = None) -> np.ndarray:
        """Up to `count` contiguous samples ending at `mark` (the current block's end): fewer, or none, where no more
        are there to read"""
        peek = self._peek()
        if peek is not None:
            end = self.index + len(self.samples) if mark is None else mark # type: ignore
            start = max(0, end - count)
            return np.asarray(peek(start, end - start), dtype=np.complex64) if end > start else np.empty(0, dtype=np.complex64)
        if not self._ring_want or self._ring_seq != self.seq:
            return np.asarray(self.samples)[-count:] if mark is None else np.empty(0, dtype=np.complex64)
        stop = len(self._ring) - (0 if mark is None else self._ring_end - mark)
        if stop <= 0:
            return np.empty(0, dtype=np.complex64)
        end = self._ring_end - len(self._ring) + stop
        run = max((s for s in self._ring_starts if s < end), default=end) # where the run the mark is in begins
        return self._ring[max(0, stop - count, stop - (end - run)):stop]

    def trigger(self):
        """An external trigger event (SCPI `*TRG`, the web page's Trigger, the console's `trigger`): the plots that wait
        for one take the next block read, the ones that do not ignore it"""
        self._trigger = True

    def want(self, nfft: int):
        """A plot transforms with `nfft` points this tick: `needed_nfft` tells the model how long a block has to be for
        the biggest, a frame being a block at least"""
        self._asked = max(self._asked, nfft)

    def reset(self):
        """Forget carried samples, call after the sample position jumps"""
        self.epoch += 1
        self._streams.clear()

    # --- model view --- #
    @property
    def samples(self) -> NDArray[np.complex64]:
        return self.model.samples

    @property
    def index(self) -> int | None:
        """The stream index of the block's first sample (None: the source does not say)"""
        sink = getattr(self.model, "sink", None)
        return getattr(sink, "block_index", None)

    @property
    def time(self) -> float | None:
        """The block's first sample's time [s: wall clock, or into a file], None when not known"""
        sink = getattr(self.model, "sink", None)
        return getattr(sink, "block_time", None)

    def losses(self) -> dict:
        """What the source lost or skipped since it started or was last retuned: {"lost": samples the radio lost, "skipped":
        samples dropped to show the newest block, "detection": how well the radio can see its own losses (pysdrlib's
        `caps.loss_detection`: "complete", "partial", "rate_only", "none"; "unknown" when it does not say, "file" for a
        recording, which has none to lose)}"""
        sink = getattr(self.model, "sink", None)
        if sink is None or not getattr(sink, "RADIO", False):
            return {"lost": 0, "skipped": 0, "detection": "file"}
        caps = getattr(getattr(sink, "dev", None), "caps", None)
        return {"lost": int(getattr(sink, "dropped", 0) or 0), "skipped": int(getattr(sink, "skipped", 0) or 0),
                "detection": str(getattr(caps, "loss_detection", None) or "unknown")}

    def level_calibration(self) -> dict | None:
        """The source's own level calibration (`Sink.level_calibration`), read once a tick"""
        if self._level_seq != self.seq:
            sink = getattr(self.model, "sink", None)
            self._level, self._level_seq = (sink.level_calibration() if sink is not None else None), self.seq
        return self._level

    def calibration(self, cal_db: float, ext_gain: float, cal_source: str = "auto") -> tuple[float, float]:
        """(cal_db, ext_gain) to scale levels with: the source's own offset to dBm at the antenna when it has one and
        `cal_source` is "auto", else the given manual values. ext_gain stays the user's, for hardware pysdrlib doesn't know"""
        cal = self.level_calibration() if cal_source == "auto" else None
        if cal is not None and cal["offset"] is not None:
            return cal["offset"], ext_gain
        return cal_db, ext_gain

    def can_sweep(self) -> bool:
        """The source is a radio that can be retuned across a span"""
        return bool(getattr(getattr(self.model, "sink", None), "RADIO", False))

    def tune_range(self) -> tuple[float, float] | None:
        """The lowest and highest frequency the radio tunes, None when not known"""
        return self.model.sink.tune_range() if self.can_sweep() else None

    def sweep_channel(self) -> int | None:
        """A channel of the radio, other than the one streaming, that tunes on its own: None when there is none"""
        fn = getattr(getattr(self.model, "sink", None), "sweep_channel", None)
        return cast("int | None", fn()) if callable(fn) else None

    def sweep(self, freqs, count: int, offset: float = 0.0, aside: bool = False):
        """[(frequency, samples)]: `count` samples at each of `freqs`, the radio retuned to each in turn (offset: see `Sink.sweep`).
        `aside`: on the other channel, the one streaming left as it is"""
        if aside:
            return self.model.sink.sweep(freqs, count, offset, aside=True)
        return self.model.sink.sweep(freqs, count, offset)

    def can_transmit(self) -> bool:
        """The source is a radio that may transmit (--allow-tx) and can"""
        sink = getattr(self.model, "sink", None)
        return bool(getattr(sink, "RADIO", False) and sink.can_transmit()) # type: ignore

    def why_not_transmit(self, transmit: bool) -> str | None:
        """Why a stimulus plot cannot send one (not a radio that transmits; its Transmit setting off), or None"""
        if not self.can_transmit():
            return "needs a live radio that transmits, and --allow-tx"
        if not transmit:
            return "transmit is off: cable the transmitter to the receiver (through an attenuator, or a load), set the transmit gain, and turn Transmit on"
        return None

    def stimulate(self, burst, tail: float = 0.01, clean: bool = False):
        """(samples, meta): `burst` transmitted once and received back (see `SinkLive.stimulate`)"""
        return self.model.sink.stimulate(burst, tail, clean=clean)

    def swept_calibration(self, freq: float, cal_db: float, ext_gain: float, cal_source: str = "auto") -> tuple[float, float]:
        """`calibration` for the step at `freq` of a sweep on the other channel: that channel's own, not the shown one's"""
        cals = getattr(getattr(self.model, "sink", None), "swept_cals", {})
        cal = cals.get(float(freq)) if cal_source == "auto" else None
        if cal is not None and cal["offset"] is not None:
            return cal["offset"], ext_gain
        return cal_db, ext_gain

    def swept_cals(self) -> dict:
        """{frequency: level calibration} of the steps of the last `sweep`, when it ran on the other channel"""
        return dict(getattr(getattr(self.model, "sink", None), "swept_cals", {}))

    def aside_level_calibration(self, cals: dict) -> dict | None:
        """`level_calibration` for a sweep on the other channel, whose steps had `cals` (none yet: that channel's now).
        One answer for all of them: the worst accuracy, the lowest input limit, an offset only when every step had one"""
        if not cals:
            sink = getattr(self.model, "sink", None)
            return sink.level_calibration(self.sweep_channel()) if sink is not None else None
        known = [c for c in cals.values() if c is not None]
        if not known:
            return None
        every = len(known) == len(cals) and all(c["offset"] is not None for c in known)
        return {"offset": known[0]["offset"] if every else None,
                "accuracy": max((c["accuracy"] for c in known if c["accuracy"] is not None), default=None),
                "max_input_dbm": min((c["max_input_dbm"] for c in known if c["max_input_dbm"] is not None), default=None)}

    def swept_clipped(self) -> list[tuple[float, float]]:
        """[(frequency, share of samples at full scale)] of the steps of the last `sweep` that clipped"""
        return self.model.sink.swept_clipped

    @property
    def fs(self) -> float:
        return self.model.get_fs()

    @property
    def cf(self) -> float:
        return self.model.get_cf()

    @property
    def nfft(self) -> int:
        return self.model.get_nfft()

    @property
    def overlap(self) -> float:
        return self.model.get_overlap()

    def freq_range(self) -> tuple[float, float]:
        fs, cf = self.fs, self.cf
        return cf - fs/2, cf + fs/2

    def hop(self, mode: str, nfft: int) -> int:
        if mode == SWEPT:
            return nfft
        if mode == RT:
            return max(1, int(nfft * (1 - self.overlap)))
        raise ValueError(f"unknown mode {mode!r}")

    @property
    def paired(self) -> bool:
        """The source receives a second channel at the same instants (`samples_b`)"""
        return self.model.samples_b is not None

    @property
    def gain_offset_b(self) -> float | None:
        """dB that puts the second channel's levels on the first's scale (None: not known)"""
        return self.model.gain_offset_b

    def _stream(self, mode: str, window: str, nfft: int | None, second: bool = False) -> Stream:
        nfft = nfft or self.nfft
        key = (nfft, self.hop(mode, nfft), window, second)
        stream = self._streams.get(key)
        if stream is None:
            stream = self._streams[key] = Stream(*key[:3])
        stream.advance(self.model.samples_b if second else self.samples, self.seq)
        return stream

    def spectra(self, mode=SWEPT, window="blackman", nfft: int | None = None, last: bool = False, second: bool = False) -> np.ndarray:
        """(k, nfft) complex spectra, centered on cf, of the frames completed by this tick's block (read-only).
        `last`: just the newest frame, for a plot that shows one row. `second`: of the second channel (`paired`)"""
        return self._stream(mode, window, nfft, second).frames(last)

    def psd(self, mode: str, window: str, unit: str, cal_db: float, ext_gain: float, nfft: int | None = None,
            last: bool = False, second: bool = False, flat: bool = False) -> np.ndarray:
        """The spectra in dB of `unit`, computed once for the plots asking for the same this tick (read-only).
        `flat`: the receiver's response (`flatness`) taken out, when one was measured at this sample rate"""
        fs = self.fs
        gain = self.flat_gain(fs, nfft or self.nfft) if flat else None
        def make(power):
            psd = units.scale_power(power, fs, windows.window(window, power.shape[-1]), unit, cal_db, ext_gain)
            return psd if gain is None else psd - gain.astype(psd.dtype)
        return self._stream(mode, window, nfft, second).psd((fs, unit, cal_db, ext_gain, gain is not None and id(self.flatness)), make, last)

    def front_end(self) -> tuple:
        sink = getattr(self.model, "sink", None)
        return sink.front_end() if sink is not None else ()

    def store_flatness(self, flatness):
        """Keep (None: forget) a response measured through the source as it is now"""
        self.flatness, self._flat_front = flatness, self.front_end()

    def flat_here(self) -> bool:
        """There is a flatness, measured through this radio, channel and filter (or file)"""
        return self.flatness is not None and self._flat_front == self.front_end()

    def flat_gain(self, fs: float, n: int) -> np.ndarray | None:
        """The flatness on `n` bins at `fs`, None without one measured at that rate through this front end"""
        return self.flatness.at(fs, n) if self.flatness is not None and self.flat_here() else None
