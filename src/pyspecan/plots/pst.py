import numpy as np

from .. import settings
from ..measure import poi
from ..measure.dual import mean_db
from ..utils import matrix
from .base import About, plot
from .frame import IMAGE, LINE, RED, YELLOW, Axis, Frame, Image, Trace, fmt_time
from .freq import FreqPlot
from .settings import SETTING_CMAP, Setting, override, parse_time, time_text
from .source import RT
from .triggers import DensityMixin
from .zoom import ZOOM_SETTINGS, ZoomMixin


@plot("Persistence")
class PST(ZoomMixin, DensityMixin, FreqPlot):
    """Persistence histogram of the block's overlapped frames, the chance of a frame passing each frequency / level pixel,
    with the live trace and a max hold over it"""
    TITLE = "Persistence"
    CATEGORY = "Spectrum"
    ABOUT = About(
        data='Every overlapped (realtime) frame of the block as a dB trace, drawn into a frequency / '
             'level histogram: brightness is how often frames pass each cell, cells lit earlier fade as a'
             ' ghost',
        shows='A density of level against frequency (color: how often), the live trace and a max hold '
              'over it',
        use=(
            'Catch intermittent and bursty signals a normal sweep averages away',
            'See a signal hidden under another (two levels at one frequency)',
            'Spot frequency hopping or agile emitters',
        ),
        cost=6,
    )
    FEATURES = frozenset({IMAGE, LINE})
    SETTINGS = override(FreqPlot.SETTINGS, vbw={"default": "auto", "auto": 0.0}) + (
        SETTING_CMAP.with_(default="hot"),
        Setting("x", "Width", "int", default=0, min=0, max=8192, help=f"histogram x pixels (0: one per FFT bin, at most {settings.pst.MAX_WIDTH})", group="Display", advanced=True),
        Setting("y", "Height", "int", default=600, min=16, max=4096, help="histogram y pixels", group="Display", advanced=True),
        Setting("style", "Style", "select", default="vector", options=("vector", "dot"), reset=True,
                help="vector joins neighbouring bins, dot plots only the bins", group="Display", advanced=True),
        Setting("ghost", "Ghost", "number", default=0.35, min=0.0, max=1.0, step=0.05,
                help="how bright pixels that were lit earlier but are not now stay, 0 hides them", group="Display"),
        Setting("persistence", "Ghost time (s)", "number", default=0.0, min=0.0, max=600.0, step=1,
                help="signal time for the ghost to fade away (0: it stays until reset)", group="Display"),
        Setting("contrast", "Contrast", "number", default=1000.0, min=1.0, max=100000.0, step=100,
                help="how far rare hits are lifted: a pixel needs about 1/contrast of the frames to show, higher shows rarer events", group="Display", advanced=True),
        Setting("poi_time", "POI duration", "text", default="", coerce=time_text, hint="a signal's length, 10u", group="Trace",
                help="the length of a signal to read the probability of intercept for, blank for only the 100% duration"),
        Setting("poi_tol", "POI accuracy (dB)", "number", default=1.0, min=0.1, max=6.0, step=0.5, group="Trace",
                help="how far under a continuous signal's level a short one may read and still count as seen: the 100% duration "
                     "within that (0.1 to 6 dB) is also given, from the window and the overlap"),
        Setting("show_live", "Live trace", "check", default=False, help="the latest FFT over the histogram", group="Trace"),
        Setting("show_max", "Max hold", "check", default=False, help="max hold trace over the histogram", group="Trace"),
        Setting("hold_alpha", "Max hold intensity", "number", default=0.5, min=0.05, max=1.0, step=0.05,
                help="opacity of the max hold trace, 1 can not be told from the live trace", group="Trace"),
    ) + DensityMixin.BOX_SETTINGS + ZOOM_SETTINGS

    def reset(self):
        super().reset()
        self._seen = None # the brightest each pixel has been, 0-1
        self._key = None
        self._max = None

    def changed(self, key):
        super().changed(key)
        if key == "show_max":
            self._max = None # restart the hold when toggled

    def zoomed_rows(self, rows):
        """(rows to draw, the frequencies they span or None for the whole axis, readout): a zoom window's bins, from a
        finer FFT when the plot's own has too few of them"""
        n = rows.shape[-1]
        bins = self.window_bins(n)
        if bins is None:
            return rows, None, []
        size = self.zoom_nfft(n)
        got = None if size is None else self.fine_samples(size, settings.zoom.PST_FRAMES, max(1, size // 4))
        if got is not None:
            x, size = got
            freqs, fine = self.fine_rows(x, size, max(1, size // 4))
            step = self.source.fs / size
            return fine, (float(freqs[0]), float(freqs[-1] + step)), [self.zoom_readout(size)]
        i, j = bins
        fmin, _ = self.source.freq_range()
        step = self.source.fs / n
        return rows[:, i:j], (fmin + i * step, fmin + j * step), []

    def _histogram(self, rows, btm, top, span=None):
        """What is lit by this block shows at full brightness and goes dark the moment it stops. Where it was lit
        earlier it shows as a dimmer ghost of the same colours"""
        width = self.x or min(rows.shape[-1], settings.pst.MAX_WIDTH) # (more columns than a plot has pixels only cost)
        build = matrix.cvec if self.style == "vector" else matrix.dot
        hits = build(width, self.y, rows.T, top, btm) # frames through each pixel: 0 to all of them
        # a fixed, logarithmic map of the probability a frame passes through a pixel to colour, so block size does not
        # matter: the colours mean the same thing every block (no flicker), and a noise floor spread over many pixels is
        # as visible as a carrier on a few. Read from a table, a value a count: far fewer than there are pixels
        colour = np.log1p(np.arange(len(rows) + 1, dtype=np.float32) / len(rows) * self.contrast)
        colour *= 1.0 / np.log1p(self.contrast)
        new = np.minimum(colour, 1.0).take(hits)
        key = (hits.shape, btm, top, span)
        if key != self._key or self._seen is None: # axes moved, history no longer lines up
            self._key = key
            self._seen = new.copy()
        else:
            if self.persistence > 0:
                span = len(rows) * self.source.hop(RT, rows.shape[-1]) / self.source.fs # signal time of this block
                self._seen *= 0.05 ** (span / self.persistence)
            np.maximum(self._seen, new, out=self._seen)
        if self.ghost <= 0:
            return (new * 255.0).astype(np.uint8)
        shown = np.where(hits > 0, new, self._seen * self.ghost)
        return (shown * 255.0).astype(np.uint8)

    def build_traces(self, raw):
        out = []
        if self.show_max:
            hi = raw.max(axis=0)
            if self._max is None or len(self._max) != len(hi):
                self._max = hi.copy()
            else:
                np.maximum(self._max, hi, out=self._max)
            out.append(Trace(self._max, color=RED, name="max", alpha=self.hold_alpha, width=1.0))
        if self.show_live:
            out.append(Trace(raw[-1], color=YELLOW, name="live", width=1.0))
        return out

    def poi_readout(self, nfft: int) -> list[tuple[str, str]]:
        """Probability of intercept: the shortest signal that is caught at full level whatever its timing, and the chance
        for one of the given length. A frame has to fit inside the signal (a part of one reads low), and a new frame starts
        every hop, so a signal of N + hop - 1 samples always holds one and a shorter one holds one hop's share of the time.
        Frames follow each other with no gap inside a block; between blocks a radio is not gapless. The second figure is
        `measure.poi`'s: the shortest signal whose best frame reads within `poi_tol` dB wherever it falls (the window's
        weight counts: a signal in a frame's tail reads low)"""
        fs, hop = self.source.fs, self.source.hop(RT, nfft)
        out = [("100% POI", fmt_time((nfft + hop - 1) / fs)),
               (f"100% POI, {self.poi_tol:g} dB", fmt_time(poi.min_duration(fs, nfft, self.source.overlap, self.window, float(self.poi_tol))))] # type: ignore
        if self.poi_time: # type: ignore
            n = parse_time(self.poi_time) * fs # type: ignore
            p = 1.0 if n >= nfft + hop - 1 else max(0.0, (n - nfft + 1) / hop)
            out.append((f"POI at {fmt_time(n / fs)}", f"{100 * min(p, 1.0):.0f}%"
                        + ("" if n >= nfft else f" (under a frame of {fmt_time(nfft / fs)}: it reads low)")))
        return out

    def density_readout(self, raw) -> list[tuple[str, str]]:
        """How often the frames pass through the density box (the density at a point), nothing without a box"""
        got = self.box_density(raw)
        return [] if got is None else self.box_readout(got, len(raw))

    def gap_readout(self) -> list[tuple[str, str]]:
        """Whether the analysis was gapless: samples the radio lost or the plot skipped to keep up since it started, and when
        none were seen, whether the radio could have seen them (a loss it can't detect is not a loss that did not happen)"""
        g = self.source.losses()
        if g["detection"] == "file":
            return [("Gaps", "none: a recording")]
        if g["lost"] or g["skipped"]:
            return [("Gaps", f"{g['lost']} lost, {g['skipped']} skipped: a burst in them was not seen")]
        sure = g["detection"] == "complete"
        return [("Gaps", "none lost or skipped" if sure else f"none seen (the radio's loss detection: {g['detection']})")]

    def render(self):
        raw = self.psd_rows(RT, smooth=False)
        if not len(raw):
            return None
        self.last = mean_db(raw) # what markers measure
        nfft = raw.shape[-1]
        rows, image_x, zoomed = self.zoomed_rows(self.smooth(raw))
        btm, top = self.y_range(rows)
        data = self._histogram(rows, btm, top, image_x)
        fmin, fmax = self.source.freq_range()
        frame = Frame([Axis(
            xmin=fmin, xmax=fmax, xfmt="freq", ymin=btm, ymax=top, offscale=self.offscale(rows, btm, top),
            image=Image(data[::-1], cmap=self.cmap, x=image_x), # matrix row 0 is the lowest level
            traces=self.build_traces(raw) + self.box_trace(nfft),
        )], title=f"{self.TITLE} - {len(rows)} FFTs", readout=self.rbw_readout(nfft) + zoomed + self.density_readout(raw)
            + self.poi_readout(nfft) + self.gap_readout())
        self.apply_markers(frame)
        return frame
