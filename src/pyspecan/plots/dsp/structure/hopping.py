"""Hopping: the dwells of a frequency hopper"""
import numpy as np

from ....measure import units
from ...base import About, plot
from ...frame import BLUE, GREEN, IMAGE, LINE, Axis, Band, Frame, Image, Table, TableRow, fmt_time
from ...parse import fmt_hz
from ...reduce import db_image
from ...settings import SETTING_CMAP, Setting
from ..common import DSPPlot, Job


# --- hopping --- #
def track_hops(x: np.ndarray, fs: float, nfft: int, snr_db: float):
    """(rpps Hops, the short-time spectrum in dB) of the block. Runs on a Job's thread"""
    from rpps.analysis.spectrum import hopping
    h = hopping.track(x, fs, nfft=nfft, snr_db=snr_db)
    hop = nfft // 2
    k = (len(x) - nfft) // hop + 1
    S = np.abs(np.fft.fftshift(np.fft.fft(x[np.arange(nfft)[None, :] + hop * np.arange(max(k, 0))[:, None]] * np.hanning(nfft), axis=1), axes=1)) ** 2
    return h, 10 * np.log10(np.maximum(S, units.FLOOR))


@plot("Hopping")
class Hopping(DSPPlot):
    """A frequency hopper's dwells over the whole span: a short-time spectrum (frames much shorter than a dwell) with
    each dwell rpps finds boxed, and below it how often each channel of the hop set was visited since the last
    reset. The readout has the hop set (channels, their spacing), the dwell time and the hop rate"""
    TITLE = "Hopping"
    CATEGORY = "Channel and signal analysis"
    FEATURES = frozenset({LINE, IMAGE})
    ABOUT = About(
        data="The whole block, a short-time spectrum (FFT frames overlapping by half); each frame's strongest peak over "
             "its floor, runs of frames on one channel made dwells (rpps.analysis.spectrum.hopping), in the background",
        shows="Frequency against time with every dwell boxed; the visits to each channel since the last reset; the hop "
              "set, its spacing, the dwell time and hop rate",
        use=("Measure a hopper's dwell time, hop rate and channel spacing",
             "Find the hop set (and the channels a hopper avoids)",
             "Tell hopping from a wideband signal"),
        cost=8, # the tracking included (on its own thread)
    )
    SETTINGS = DSPPlot.SETTINGS + (
        Setting("nfft", "FFT size", "select", default="256", options=("64", "128", "256", "512", "1024", "2048"), reset=True,
                group="Hopping", help="frame length: shorter than a dwell, with bins narrower than the channel spacing"),
        Setting("snr_db", "SNR (dB)", "number", default=6.0, min=0.0, max=40.0, step=1, reset=True, group="Hopping",
                help="how far a frame's peak must rise over its median bin to count"),
        SETTING_CMAP,
    )

    def reset(self):
        super().reset()
        self.job = Job.renew(self.__dict__.get("job"), "hopping")
        self.visits: dict[float, int] = {} # channel (absolute Hz) -> dwells seen there
        self._counted = None                # the result the visits include

    def render(self):
        x = np.asarray(self.source.samples)
        n = int(self.nfft) # type: ignore
        if not len(x):
            return None
        fs, cf = self.source.fs, self.source.cf
        if len(x) < 4 * n:
            return Frame([Axis(xmin=cf - fs / 2, xmax=cf + fs / 2, xfmt="freq", ylabel="Time (ms)")], title=self.TITLE,
                         readout=[("Hopping", f"the block ({len(x)} samples) is shorter than 4 FFTs: a smaller FFT size")])
        self.job.submit(track_hops, x, fs, n, self.snr_db, copy=True) # type: ignore
        lo, hi = cf - fs / 2, cf + fs / 2
        res = self.job.result
        readout = []
        if res is None:
            axes = [Axis(xmin=lo, xmax=hi, xfmt="freq", ymin=0.0, ymax=len(x) / fs * 1e3, ylabel="Time (ms)")]
            return Frame(axes, title=self.TITLE, readout=self.job.readout())
        h, db = res
        if res is not self._counted:
            self._counted = res
            tol = 2 * fs / n
            for d in h.dwells:
                f = cf + d.freq
                near = min(self.visits, key=lambda c: abs(c - f), default=None)
                key = near if near is not None and abs(near - f) <= tol else f
                self.visits[key] = self.visits.get(key, 0) + 1
        T = (len(db) * (n // 2) + n // 2) / fs * 1e3
        w = (h.spacing * 0.8) if h.spacing else 2 * fs / n
        boxes = [Band(cf + d.freq - w / 2, cf + d.freq + w / 2, GREEN, 0.18, ylo=d.start * 1e3, yhi=d.end * 1e3)
                 for d in h.dwells[:400]]
        axes = [Axis(xmin=lo, xmax=hi, xfmt="freq", ymin=0.0, ymax=T, ylabel="Time (ms)",
                     image=Image(db_image(db), cmap=self.cmap), bands=boxes)] # type: ignore
        if self.visits:
            top = max(self.visits.values())
            bars = [Band(f - w / 2, f + w / 2, BLUE, 0.6, ylo=0.0, yhi=float(c)) for f, c in self.visits.items()]
            axes.append(Axis(xmin=lo, xmax=hi, xfmt="freq", ymin=0.0, ymax=top * 1.15, ylabel="Dwells", bands=bars))
        readout.append(("Hopping", "yes" if h.hopping else "no"))
        readout.append(("Channels", f"{len(h.channels)} this block, {len(self.visits)} seen"))
        if h.spacing:
            readout.append(("Spacing", fmt_hz(h.spacing)))
        if h.dwell:
            readout += [("Dwell", fmt_time(h.dwell)), ("Rate", f"{h.rate:.1f} hops/s")]
        readout.append(("Active", f"{100 * h.active:.0f}%"))
        readout += self.job.readout()
        rows = [TableRow(f"C{k}", [f"C{k}", fmt_hz(f), str(c)]) for k, (f, c) in enumerate(sorted(self.visits.items()), 1)]
        return Frame(axes, title=self.TITLE, readout=readout, table=Table(["", "Channel", "Dwells"], rows))


