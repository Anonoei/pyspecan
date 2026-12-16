"""Cepstrum and modulation spectrum: the periodic structure of a spectrum, and of a signal's envelope"""
import numpy as np

from ..utils import fft
from .base import About, plot
from .frame import GREEN, RED, YELLOW, Axis, Frame, Marker, Trace, fmt_time
from .freq import FreqPlot
from .parse import fmt_hz, freq_text, hz
from .settings import Setting
from .source import RT

MODES = ("cepstrum", "modulation")


@plot("Cepstrum")
class Cepstrum(FreqPlot):
    """Two spectra of something that is itself periodic. The **cepstrum** is the spectrum of the log spectrum: harmonics of
    one fundamental and the echoes of a signal make ripples in the spectrum that are a peak at the quefrency of their spacing's
    reciprocal (an echo `d` seconds late, a harmonic series every `1/d` Hz). The **modulation** spectrum is the spectrum of the
    signal's power envelope (in the band `Band centre` +- `Band width`, or all of it): a peak at each rate the signal's level
    varies at, with its depth"""
    TITLE = "Cepstrum"
    MARKERS = False # not a level against frequency: what markers measure
    CATEGORY = "Spectrum"
    ABOUT = About(
        data="Cepstrum: the real inverse transform of the block's mean log spectrum. Modulation: the transform of the power envelope "
             "of the (band filtered) signal",
        shows="Cepstrum: the log spectrum's periodic content against quefrency (a time), peaks marked. Modulation: the envelope's level "
              "against modulation frequency",
        use=("Find the spacing of harmonics or sidebands, or the delay of an echo or multipath", "Measure the rate of an amplitude modulation or a pulse train",
             "Look for hidden periodicity a spectrum only hints at"),
        cost=0.4,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("mode", "Mode", "select", default=MODES[0], options=MODES, group="Measurement", help="cepstrum, or the modulation spectrum of the envelope"),
        Setting("band_center", "Band centre", "text", default="", coerce=freq_text, hint="all", group="Measurement",
                help="modulation: the centre of the band the envelope is taken in; blank takes the selected band, or the whole signal"),
        Setting("band_width", "Band width", "text", default="", coerce=freq_text, hint="all", group="Measurement",
                help="modulation: the width of that band"),
        Setting("peaks_n", "Peaks", "int", default=3, min=1, max=10, group="Measurement", help="how many peaks are listed"),
    )

    def render(self):
        return self.cepstrum() if self.mode == MODES[0] else self.modulation() # type: ignore

    def listed(self, x: np.ndarray, y: np.ndarray, fmt, first: int) -> list[tuple[str, str]]:
        """The strongest local maxima from index `first`, as readout rows"""
        out, k = [], np.flatnonzero((y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:])) + 1
        for i in k[k >= first][np.argsort(-y[k[k >= first]])][: int(self.peaks_n)]: # type: ignore
            out.append((f"Peak {len(out) + 1}", fmt(x[i], y[i])))
        return out

    def peak_marks(self, x: np.ndarray, y: np.ndarray, first: int) -> list[Marker]:
        k = np.flatnonzero((y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:])) + 1
        k = k[k >= first]
        return [Marker(float(x[i]), float(y[i]), str(n + 1), RED) for n, i in enumerate(k[np.argsort(-y[k])][: int(self.peaks_n)])] # type: ignore

    def cepstrum(self):
        rows = self.psd_rows(RT, smooth=False)
        if not len(rows):
            return None
        y = rows.mean(axis=0).astype(np.float64) # the mean log spectrum, dB
        n = len(y)
        c = fft.ifft(y - y.mean()).real[: n // 2]
        q = np.arange(n // 2) / self.source.fs # seconds: the spacing of the log spectrum's samples is 1 / (n bins in fs)
        c, q = c[2:], q[2:]
        readout = [("Quefrency", f"{fmt_time(q[0])} to {fmt_time(q[-1])}")]
        readout += self.listed(q, c, lambda t, v: f"{fmt_time(float(t))}: spacing {fmt_hz(1 / float(t))}, {float(v):.2f} dB", 0)
        top = float(max(np.abs(c).max(), 1e-3))
        return Frame([Axis(xmin=float(q[0]), xmax=float(q[-1]), ymin=-1.1 * top, ymax=1.1 * top, xfmt="time", xlabel="Quefrency",
                           ylabel="Cepstrum (dB)", traces=[Trace(c, q, color=YELLOW, name="cepstrum")],
                           markers=self.peak_marks(q, c, 0))], title=self.TITLE, readout=readout)

    def modulation(self):
        src = self.source
        x, fs = np.asarray(src.samples), src.fs
        if len(x) < 256:
            return None
        sel = None if self.band_center or self.band_width else self.selected_band() # type: ignore
        if sel or (self.band_center and self.band_width): # type: ignore
            spec = fft.fft(x)
            f = np.fft.fftfreq(len(x), 1 / fs)
            c, w = (sel[0] - src.cf, sel[1]) if sel else (hz(self.band_center, 0) - src.cf, hz(self.band_width, 0)) # type: ignore
            spec[np.abs(f - c) > w / 2] = 0
            x = fft.ifft(spec)
        half = bool(self.band_center) != bool(self.band_width)
        env = np.abs(x) ** 2
        mean = float(env.mean())
        if not mean > 0:
            return None
        win = np.hanning(len(env))
        e = fft.rfft((env - mean) * win)
        f = np.fft.rfftfreq(len(env), 1 / fs)
        depth = 2 * np.abs(e) / np.sum(win) / mean # peak of the power ripple over its mean
        keep = (f > 0) & (f <= fs / 10)
        f, depth = f[keep], depth[keep]
        db = 20 * np.log10(np.maximum(depth, 1e-6))
        readout = [("Envelope", f"mean power {10 * np.log10(mean):.1f} dBFS"), ("Resolution", fmt_hz(fs / len(env)))]
        readout += self.listed(f, depth, lambda hz_, d: f"{fmt_hz(float(hz_))}, depth {float(d) * 100:.1f}% of the mean power", 1)
        if half:
            readout.append(("Band", "set both Band center and Band width to take a band: the whole signal is used"))
        return Frame([Axis(xmin=float(f[0]), xmax=float(f[-1]), ymin=float(db.max()) - 80, ymax=float(db.max()) + 5, xfmt="freq",
                           xlabel="Modulation frequency", ylabel="Depth (dB re mean power)", traces=[Trace(db, f, color=GREEN, name="modulation")],
                           markers=[Marker(m.x, float(db[int(np.argmin(np.abs(f - m.x)))]), m.label, RED) for m in self.peak_marks(f, depth, 1)])],
                     title=self.TITLE, readout=readout)
