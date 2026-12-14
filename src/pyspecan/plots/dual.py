"""Plots on a second receive channel received with the first (`--pair`, the radio's Second channel control)

The two channels of a radio such as the B210 share their tuning but have a gain and an input each, so one signal split to both
(or two antennas) gives two views of the same band:

- **Dual Gain** runs them at a high and a low gain and merges the traces: the low gain one where it is above its own floor (the
  high gain one may be overloaded there), the high gain one elsewhere (it has the lower noise). Bins where they disagree are a
  product of the receiver's own overload, not a signal.
- **Cross Spectrum** averages the channels' cross spectrum: their own receiver noise is not shared, so it averages away and
  the floor falls below what either channel alone can show, and the coherence says which bins carry a signal both receive.
"""
import numpy as np

from .. import settings
from ..measure import dual, units, windows
from .base import About, plot
from .frame import BLUE, GREEN, RED, YELLOW, Axis, Band, Frame, Trace
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting, without
from .source import SWEPT


class PairPlot(FreqPlot):
    """A spectrum plot of the two channels"""
    CATEGORY = "Spectrum"
    NEEDS_RADIO = True # a source that can have two channels
    SETTINGS = without(FreqPlot.SETTINGS, "vbw")

    def rows(self, second: bool) -> np.ndarray:
        """(k, nfft) psd of this block's frames of a channel; the second on the first's scale (its gain difference added)"""
        cal, ext = self.calibration()
        n = self.plot_nfft()
        psd = self.with_factor(self.source.psd(SWEPT, self.window, self.unit, cal, ext, nfft=n, second=second, flat=self.flat_corr)) # type: ignore
        if second and self.source.gain_offset_b is not None:
            psd = psd + self.source.gain_offset_b
        return psd

    def with_factor(self, y: np.ndarray) -> np.ndarray:
        """`y` (rows of bins, or one) with the antenna factor and the transducer table added"""
        return y + np.asarray(self.factor(self.bin_freqs(y.shape[-1]))).astype(y.dtype) if self.has_factor() else y

    def not_paired(self):
        fmin, fmax = self.source.freq_range()
        return Frame([Axis(xmin=fmin, xmax=fmax, xfmt="freq")], title=self.TITLE,
                     readout=[("Second channel", "off: choose it in the Radio controls (or start with --pair N)")])

    def line(self, y: np.ndarray, **kw) -> Trace:
        x, y = self.reduced(y, settings.dual.POINTS) if len(y) > 2 * settings.dual.POINTS else (None, y)
        return Trace(y, x, **kw)


@plot("Dual Gain")
class DualGain(PairPlot):
    """The first channel (the high gain) and the second (low gain, put on its scale) and the merge of both"""
    TITLE = "Dual Gain"
    ABOUT = About(
        data="Both channels' frames, scaled the same, the second with the gain difference the radio reports added; the power "
             "average of the block's frames; the second channel is taken where it is over its own floor by the margin, the first elsewhere",
        shows="The merged trace (yellow, with the markers), the high gain channel (blue) and the low gain channel (green), and "
              "the bins where they disagree beyond the tolerance, shaded red: what the high gain channel makes itself",
        use=("Measure a weak signal beside a strong one without the strong one overloading the receiver: the dynamic range of both gains",
             "Tell a real signal from the receiver's own overload products: those appear in the high gain trace only",
             "See how far the high gain channel is from compressing"),
        cost=0.5,
    )
    SETTINGS = PairPlot.SETTINGS + (
        Setting("margin", "Margin", "number", default=10.0, min=0.0, max=60.0, step=1, group="Measurement",
                help="dB over the low gain channel's noise floor from which its level is trusted over the high gain channel's"),
        Setting("tolerance", "Tolerance", "number", default=6.0, min=0.5, max=40.0, step=0.5, group="Measurement",
                help="dB the channels may differ by before the bin is called a product of the receiver's own overload"),
    )

    def render(self):
        if not self.source.paired:
            return self.not_paired()
        high, low = self.rows(False), self.rows(True)
        if not len(high) or not len(low):
            return None
        a, b = dual.mean_db(high), dual.mean_db(low)
        m = dual.merge(a, b, self.margin, self.tolerance) # type: ignore
        self.last = m.level
        btm, top = self.y_range(m.level)
        fmin, fmax = self.source.freq_range()
        n = len(a)
        freqs = self.bin_freqs(n)
        step = self.source.fs / n
        bad = np.flatnonzero(m.internal)
        bands = []
        if len(bad):
            starts = np.concatenate(([0], np.flatnonzero(np.diff(bad) > 1) + 1))
            ends = np.concatenate((starts[1:], [len(bad)])) - 1
            bands = [Band(float(freqs[bad[s]]), float(freqs[bad[e]] + step), RED, 0.25) for s, e in zip(starts[:100], ends[:100])]
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ymin=btm, ymax=top, offscale=self.offscale(m.level, btm, top), bands=bands,
            traces=[self.line(a, color=BLUE, name="high gain", width=1.0), self.line(b, color=GREEN, name="low gain", width=1.0),
                    self.line(m.level, color=YELLOW, name="merged")],
        )], title=self.TITLE, readout=self.rbw_readout(n) + self.readout(m, bad, freqs))
        self.apply_markers(frame)
        return frame

    def readout(self, m, bad, freqs) -> list[tuple[str, str]]:
        offset = self.source.gain_offset_b
        out = [("Gain difference", "not known: set a gain on each channel (Gain and Second channel gain)" if offset is None else f"{abs(offset):.1f} dB (the second channel's gain is {'lower' if offset > 0 else 'higher'})"),
               ("Low gain floor", f"{m.floor:.1f} dB"), ("From low gain", f"{int(m.from_low.sum())} of {len(m.level)} bins")]
        if offset is not None and offset < 0:
            out.append(("Gains", "the second channel has the higher gain: set it lower than the first for the merge to extend the range"))
        out.append(("Internal", "none" if not len(bad) else f"{len(bad)} bins disagree, the first at {fmt_hz(float(freqs[bad[0]]))}"))
        return out


@plot("Cross Spectrum")
class CrossSpectrum(PairPlot):
    """|Sxy| of the two channels averaged, their own spectrum for comparison, and the coherence"""
    TITLE = "Cross Spectrum"
    ABOUT = About(
        data="Both channels' frames, scaled the same; the cross spectrum of each frame pair averaged over the last Averages "
             "frames (running); its magnitude in the unit, the coherence |Sxy|^2/(Sxx Syy) and the phase between the channels",
        shows="The cross spectrum (yellow, with the markers) against the first channel's own spectrum (blue): the floor falls about "
              "5 log10(n) dB below it with n averages, since each receiver's noise is its own; under it the coherence (0 to 1) "
              "and the channels' phase difference",
        use=("Measure a signal below the receivers' own noise floor: split it to both inputs and average",
             "Measure phase noise and low level spurs beyond a single receiver's limit",
             "Tell what both channels receive (coherence near 1) from what is only noise or a receiver's product (near 0)",
             "Read the delay or phase between two antennas"),
        cost=1.2,
    )
    SETTINGS = PairPlot.SETTINGS + (
        Setting("avg", "Averages", "int", default=100, min=1, max=100000, step=10, reset=True, group="Measurement",
                help="frames averaged (a running average once that many are in): the noise floor falls 5 log10(n) dB with n. "
                     "Split the input to both channels: a splitter costs 3 dB, which the averaging has to win back"),
    )

    def reset(self):
        super().reset()
        self.cross = dual.Cross(self.avg) # type: ignore
        self._seen = None # (epoch, seq) of the last block averaged: a redraw of the same block adds nothing

    def render(self):
        if not self.source.paired:
            return self.not_paired()
        n = self.plot_nfft()
        block = (self.source.epoch, self.source.seq)
        if block != self._seen:
            self._seen = block
            a = self.source.spectra(SWEPT, self.window, n)
            b = self.source.spectra(SWEPT, self.window, n, second=True)
            if len(a) and len(b) and len(a) == len(b):
                self.cross.add(a, b)
        sxx = self.cross.sxx # set with sxy
        if self.cross.sxy is None or sxx is None:
            return None
        fs = self.source.fs
        cal, ext = self.calibration()
        # |Sxy| has the units of a power spectrum: scale its square root as the amplitude of one
        win = windows.window(self.window, n)
        power = self.with_factor(self.flatten(units.scale(np.sqrt(self.cross.power)[None], fs, win, self.unit, cal, ext)[0], fs))
        own = self.with_factor(self.flatten(units.scale(np.sqrt(sxx)[None], fs, win, self.unit, cal, ext)[0], fs))
        self.last = power
        btm, top = self.y_range(np.maximum(power, own))
        fmin, fmax = self.source.freq_range()
        frame = Frame([
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=btm, ymax=top, offscale=self.offscale(power, btm, top),
                 traces=[self.line(own, color=BLUE, name="channel", width=1.0), self.line(power, color=YELLOW, name="cross")]),
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=0.0, ymax=1.0, ylabel="coherence",
                 traces=[self.line(self.cross.coherence, color=GREEN, name="coherence", width=1.0)]),
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=-4.0, ymax=4.0, ylabel="phase",
                 traces=[self.line(self.cross.phase, color=RED, name="phase", width=1.0)]),
        ], title=self.TITLE, readout=self.rbw_readout(n) + [
            ("Averaged", f"{self.cross.count} of {self.cross.n} frames"),
            ("Floor", f"{float(np.median(power)):.1f} against {float(np.median(own)):.1f} a channel alone"
                      f" ({float(np.median(own) - np.median(power)):+.1f} dB, {5 * np.log10(max(self.cross.count, 1)):.1f} expected)")])
        self.apply_markers(frame)
        return frame
