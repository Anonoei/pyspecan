"""Spur Finder: lines that stay at one frequency block after block, told from signals that come and go"""
import numpy as np

from .. import settings
from .base import About, plot
from .frame import GREEN, Axis, Frame, Marker, Table, TableRow, Trace
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting
from .source import RT


@plot("Spur Finder")
class SpurFinder(FreqPlot):
    """Finds the narrow lines of a band that are always there. Every block's spectrum is searched for local maxima that stand
    `Excursion` dB over the average of the bins around them (a window of `Around` bins); a bin's **persistence** is the share
    of the blocks since the last reset it was such a maximum in. A spur of the receiver or its clock is a line at ~100 %, a
    transmission that comes and goes is a fraction. The table lists the lines at or over `Persistence`, strongest first"""
    TITLE = "Spur Finder"
    CATEGORY = "Spectrum"
    MARKERS = False
    ABOUT = About(
        data="Every block's mean RT spectrum, its narrow local maxima over their surroundings counted per bin since the last reset",
        shows="The live spectrum, the persistence of each bin below it, and a table of the persistent lines: frequency, level and persistence",
        use=("Tell the receiver's own spurs and clock lines from signals", "List the lines to ignore (or null) in a survey",
             "Check which lines move with gain, frequency or temperature, by resetting and comparing"),
        cost=0.5,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("excursion", "Excursion", "number", default=10.0, min=3.0, max=60.0, step=1, group="Spurs", reset=True,
                help="dB a line must stand over the average of the bins around it"),
        Setting("around", "Around", "int", default=64, min=8, max=1024, group="Spurs", reset=True, hint="bins", help="the window the surroundings are averaged over"),
        Setting("persistence", "Persistence", "number", default=80.0, min=10.0, max=100.0, step=5, group="Spurs", help="the share of blocks (%) a line must be found in to be listed"),
    )

    def reset(self):
        super().reset()
        self.counts: np.ndarray | None = None
        self.levels: np.ndarray | None = None
        self.blocks = 0
        self._key = None

    def _add(self, y: np.ndarray):
        key = (self.source.epoch, self.source.seq)
        if key == self._key:
            return
        self._key = key
        if self.counts is None or len(self.counts) != len(y):
            self.counts, self.levels, self.blocks = np.zeros(len(y)), np.zeros(len(y)), 0
        assert self.levels is not None
        w = int(min(self.around, len(y) // 2 * 2 - 1)) | 1 # type: ignore
        c = np.concatenate(([0.0], np.cumsum(np.pad(y, w // 2, mode="edge"))))
        around = (c[w:] - c[:-w]) / w
        peak = np.zeros(len(y), bool)
        peak[1:-1] = (y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:])
        hit = peak & (y > around + float(self.excursion)) # type: ignore
        self.levels = (self.levels * self.counts + np.where(hit, y, 0.0)) / np.maximum(self.counts + hit, 1) # mean level of the blocks it was found in
        self.counts += hit
        self.blocks += 1

    def render(self):
        rows = self.psd_rows(RT, smooth=False)
        if not len(rows):
            return None
        y = rows.mean(axis=0).astype(np.float64)
        self._add(y)
        assert self.counts is not None and self.levels is not None
        pct = 100.0 * self.counts / max(self.blocks, 1)
        f = np.asarray(self.bin_freqs(len(y)))
        fmin, fmax = self.source.freq_range()
        keep = np.flatnonzero(pct >= float(self.persistence)) # type: ignore
        keep = keep[np.argsort(-self.levels[keep])][:settings.spurs.LISTED]
        lo, hi = float(y.min()), float(y.max())
        pad = max(3.0, 0.1 * (hi - lo))
        frame = Frame([
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=lo - pad, ymax=hi + pad, ylabel="Level (dB)", traces=[Trace(y, f, name="live")],
                 markers=[Marker(float(f[i]), float(y[i]), f"S{j + 1}", GREEN) for j, i in enumerate(keep)]),
            Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=0.0, ymax=100.0, ylabel="Persistence (%)", traces=[Trace(pct, f, color=GREEN, name="persistence")]),
        ], title=self.TITLE, readout=[("Blocks", str(self.blocks)), ("Lines", str(len(np.flatnonzero(pct >= float(self.persistence)))))]) # type: ignore
        frame.table = Table(["Frequency", "Level (dB)", "Persistence"],
                            [TableRow(f"S{j + 1}", [fmt_hz(float(f[i])), f"{self.levels[i]:.1f}", f"{pct[i]:.0f}%"]) for j, i in enumerate(keep)])
        return frame
