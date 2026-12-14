"""Spectral Kurtosis: where in the band the signals are impulsive or intermittent, rather than steady or noise"""
from collections import deque

import numpy as np

from ..measure import kurtosis, units
from ..measure.dual import mean_db
from .base import About, plot
from .frame import GREEN, RED, Axis, Band, Frame, Trace
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting
from .source import SWEPT

SIGMAS = 4.0 # how far over what noise gives a bin must be to be called non-Gaussian


@plot("Spectral Kurtosis")
class SpectralKurtosis(FreqPlot):
    """The kurtosis of every frequency bin's power over the block's frames (back to back, so independent): about 0 for noise,
    -1 for a steady tone, and large where a signal comes in bursts, however weak it is under a steady one. The spectrum is
    drawn above it, and the bins over `Threshold` times what noise would scatter by are shaded and counted. `Blocks` frames
    of that many blocks are used together (more is a smaller scatter, slower to follow)"""
    TITLE = "Spectral Kurtosis"
    CATEGORY = "Spectrum"
    MARKERS = False # the second axis is not a level
    ABOUT = About(
        data="Each block's back to back frames' power in every bin: the sums of power and of its square, over the last few blocks",
        shows="The live spectrum, and below it the kurtosis of each bin (0 is noise, -1 a steady tone, large is impulsive), with the bins "
              "over the threshold shaded",
        use=("Find pulsed or intermittent signals under steady ones", "Tell a hopper or a burst transmitter from a carrier at the same level",
             "Pick the bins to look at in a band that is too busy to read in the spectrum"),
        cost=0.4,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("blocks", "Blocks", "int", default=3, min=1, max=64, group="Kurtosis", reset=True, hint="blocks", help="how many blocks' frames the estimate uses"),
        Setting("sigmas", "Threshold", "number", default=SIGMAS, min=1.0, max=20.0, step=0.5, group="Kurtosis",
                help="bins over this many times the scatter noise gives are called impulsive"),
    )

    def reset(self):
        super().reset()
        self._sums: deque = deque(maxlen=int(self.blocks)) # type: ignore # (key, s1, s2, frames) of each block
        self._key = None

    def render(self):
        rows = self.psd_rows(SWEPT, smooth=False)
        if len(rows) < 4:
            return None
        key = (self.source.epoch, self.source.seq)
        lin = units.db_to_lin(rows.astype(np.float64))
        if key != self._key:
            self._key = key
            if self._sums.maxlen != int(self.blocks): # type: ignore
                self._sums = deque(self._sums, maxlen=int(self.blocks)) # type: ignore
            self._sums.append((key, lin.sum(axis=0), (lin * lin).sum(axis=0), len(lin)))
        if not self._sums or len(self._sums[0][1]) != lin.shape[1]:
            self._sums.clear()
            return None
        s1 = np.sum([s[1] for s in self._sums], axis=0)
        s2 = np.sum([s[2] for s in self._sums], axis=0)
        m = sum(s[3] for s in self._sums)
        sk = kurtosis.spectral_kurtosis(s1, s2, m)
        sigma = kurtosis.noise_sigma(m)
        over = sk > float(self.sigmas) * sigma # type: ignore
        f = np.asarray(self.bin_freqs(len(sk)))
        fmin, fmax = self.source.freq_range()
        live = mean_db(rows)
        lo, hi = float(live.min()), float(live.max())
        pad = max(3.0, 0.1 * (hi - lo))
        top = float(max(sk.max(), 1.0)) * 1.1
        bands, edges = [], np.flatnonzero(np.diff(np.concatenate(([0], over.astype(np.int8), [0]))))
        step = f[1] - f[0] if len(f) > 1 else 1.0
        for a, b in zip(edges[::2], edges[1::2]):
            bands.append(Band(float(f[a] - step / 2), float(f[b - 1] + step / 2), color=RED, alpha=0.2))
        j = int(np.argmax(sk))
        readout = [("Frames", f"{m} in {len(self._sums)} blocks"), ("Noise scatter", f"+-{sigma:.2f}"), ("Impulsive bins", f"{int(over.sum())} of {len(sk)}")]
        if over.any():
            readout.append(("Most impulsive", f"{fmt_hz(float(f[j]))}, kurtosis {sk[j]:.1f} ({sk[j] / sigma:.0f} times the scatter)"))
        return Frame([
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=lo - pad, ymax=hi + pad, ylabel="Level (dB)", traces=[Trace(live, f, name="spectrum")]),
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=-1.5, ymax=top, ylabel="Kurtosis", traces=[Trace(sk, f, color=GREEN, name="kurtosis")], bands=bands),
        ], title=self.TITLE, readout=readout)
