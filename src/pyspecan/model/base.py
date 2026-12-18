from .. import logger
from ..utils import args
from ..utils.units import parse_ms
from .sink import Sink


class ModelConfig:
    nfft = 1024
    nfft_exp_min = 2    # the FFT size is 2**exponent, between these
    nfft_exp_max = 20
    sweep_time = 50.0   # [ms] of samples read per tick
    overlap = 0.6       # realtime frame overlap
    block_max = 1024*1024
    min_fft = 3         # fewest/most realtime frames in one block
    max_fft = 512

def check_nfft(nfft) -> int:
    """The FFT size as an int, or ValueError: a power of two within ModelConfig's exponents"""
    nfft = int(nfft)
    lo, hi = ModelConfig.nfft_exp_min, ModelConfig.nfft_exp_max
    if nfft < 1 or nfft & (nfft - 1) or not lo <= nfft.bit_length() - 1 <= hi:
        raise ValueError(f"nfft must be a power of two from {2 ** lo} to {2 ** hi}, not {nfft}")
    return nfft

def args_model(parser):
    model = args.get_group(parser, "Model")
    model.add_argument("-n", "--nfft", default=ModelConfig.nfft, type=int, help="FFT size, a power of two")
    model.add_argument("-st", "--sweep_time", default=ModelConfig.sweep_time, type=parse_ms, help="time of samples read per tick: milliseconds, or with a unit (50, 0.1s)")
    model.add_argument("--overlap", default=ModelConfig.overlap, type=float, help="realtime frame overlap")
    model.add_argument("--block_max", default=ModelConfig.block_max, type=int, help="most samples read per tick")
    model.add_argument("--min_fft", default=ModelConfig.min_fft, type=int, help="fewest realtime frames per tick")
    model.add_argument("--max_fft", default=ModelConfig.max_fft, type=int, help="most realtime frames per tick")

class Model:
    """Sample source and the parameters that decide how many samples are read per tick

    Every tick reads one block (see get_block_size). Plots cut that block into
    frames themselves, swept plots back to back and realtime plots overlapped,
    so both see every sample.
    """
    def __init__(self, sink, **kwargs):
        self.log = logger.new("model")
        self._nfft = check_nfft(kwargs.get("nfft", ModelConfig.nfft))
        self._sweep_time = float(kwargs.get("sweep_time", ModelConfig.sweep_time))
        self._overlap = float(kwargs.get("overlap", ModelConfig.overlap))
        self._block_max = int(kwargs.get("block_max", ModelConfig.block_max))
        self._min_fft = int(kwargs.get("min_fft", ModelConfig.min_fft))
        self._max_fft = int(kwargs.get("max_fft", ModelConfig.max_fft))
        self.floor_nfft = 0 # the biggest FFT a plot asked for (Source.needed_nfft): a block holds a frame of it at least

        self.sink: Sink = sink(self, **kwargs)
        self.sink.reset()

    def show(self, ind=0):
        print(" "*ind + f"{type(self).__name__} Sink:")
        self.sink.show(ind+2)

    def reset(self):
        self.log.debug("reset")
        self.sink.reset()

    @property
    def samples(self):
        return self.sink.samples

    @property
    def samples_b(self):
        """The second channel of a source that receives two together (None: it has one)"""
        return self.sink.samples_b

    @property
    def gain_offset_b(self):
        """dB that puts the second channel's levels on the first's scale (None: not known, or one channel)"""
        return self.sink.gain_offset_b

    def get_fs(self) -> float:
        return self.sink.get_fs()
    def set_fs(self, fs):
        self.sink.set_fs(fs)

    def get_cf(self) -> float:
        return self.sink.get_cf()
    def set_cf(self, cf):
        self.sink.set_cf(cf)

    def get_nfft(self):
        return self._nfft
    def set_nfft(self, nfft):
        self.log.debug("set_nfft(%s)", nfft)
        self._nfft = check_nfft(nfft)

    def get_overlap(self):
        return self._overlap
    def set_overlap(self, overlap):
        overlap = float(overlap)
        if not 0.0 <= overlap < 1.0:
            raise ValueError("overlap must be in [0, 1)")
        self._overlap = overlap

    def get_sweep_time(self):
        """[ms] of samples in one block, after limits"""
        fs = self.sink.get_fs()
        return self.get_block_size() / fs * 1000 if fs else self._sweep_time
    AUTO_FRAMES = 8 # auto sweep time: the block holds this many frames of the FFT size (before the block's limits)

    @property
    def sweep_auto(self) -> bool:
        """The sweep time follows the FFT size, sample rate and overlap (auto) rather than a time set by hand"""
        return getattr(self, "_sweep_auto", False)

    def set_sweep_time(self, ts):
        self.log.debug("set_sweep_time(%s)", ts)
        if isinstance(ts, str) and ts.strip().lower() == "auto":
            self._sweep_auto = True
            return
        self._sweep_auto = False
        ts = float(ts)
        if ts < 0:
            raise ValueError("sweep time must not be negative")
        self._sweep_time = ts

    def get_sweep_samples(self):
        """Samples the requested sweep time covers, before limits"""
        if self.sweep_auto:
            nfft = max(self._nfft, self.floor_nfft)
            return nfft + (self.AUTO_FRAMES - 1) * max(1, int(nfft * (1 - self._overlap)))
        return int(self.sink.get_fs() * (self._sweep_time/1000))

    def get_block_size(self):
        """Samples read per tick

        Covers the sweep time, but holds at least `min_fft` and at most `max_fft`
        realtime frames, and never more than `block_max` samples (one frame at least).
        """
        nfft = max(self._nfft, self.floor_nfft)
        hop = max(1, int(nfft * (1 - self._overlap)))
        hi = max(nfft, min(nfft + (self._max_fft - 1) * hop, self._block_max))
        lo = min(nfft + (self._min_fft - 1) * hop, hi)
        return int(min(max(self.get_sweep_samples(), lo), hi))
