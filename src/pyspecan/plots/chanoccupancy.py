"""Channel Occupancy: the duty cycle of each channel of a plan, from the overlapped frames"""
import numpy as np

from .. import settings
from ..measure import units
from .base import About, plot
from .frame import GREEN, YELLOW, Axis, Frame, Marker, Table, TableRow, Trace
from .freq import FreqPlot
from .parse import fmt_hz, freq_text, hz, ref_level
from .settings import Setting, override
from .source import RT


@plot("Channel Occupancy")
class ChannelOccupancy(FreqPlot):
    """How busy each channel of a plan is. The band is cut into channels of `Channel width` (blank: the span in 16); in every
    overlapped frame a channel's level is its bins' power summed, and the **duty cycle** is the share of frames since the last reset
    that level was over the threshold. The table lists each channel's duty cycle, mean and peak level; the plot draws the duty
    cycles against frequency"""
    TITLE = "Channel Occupancy"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="Every overlapped frame's PSD summed into the channels of the plan, compared to a threshold, counted per channel since the last reset",
        shows="The duty cycle of each channel against frequency, and a table of duty cycle, mean and peak level per channel",
        use=("Pick the quietest channel of a band", "Report how much each channel of an ISM band or a plan is used", "Find the channels an intermittent user hops across"),
        cost=1.1,
    )
    MARKERS = False
    SETTINGS = override(FreqPlot.SETTINGS, vbw={"default": "auto", "auto": 0.0}) + (
        Setting("channel_width", "Channel width", "text", default="", coerce=freq_text, hint="span / 16", reset=True, group="Measurement",
                help="width of every channel; blank cuts the band in 16"),
        Setting("threshold", "Threshold", "text", default="auto", coerce=ref_level, hint="auto", reset=True, group="Measurement",
                help="level a channel must pass to count as busy ('auto': 6 dB over the median channel of the first block)"),
    )

    def reset(self):
        super().reset()
        self.counts: np.ndarray | None = None
        self.mean: np.ndarray | None = None
        self.peak: np.ndarray | None = None
        self.frames = 0
        self.thr: float | None = None
        self._key = None # the block counted last: drawn again (a marker, a setting, another tab), it is not counted again

    def plan(self, n: int) -> np.ndarray:
        """The first bin of each channel (and the end) of an `n` bin spectrum"""
        width = hz(self.channel_width, 0) if self.channel_width else 0.0 # type: ignore
        k = int(round(self.source.fs / width)) if width > 0 else 16
        k = int(np.clip(k, 1, min(settings.chanoccupancy.MAX_CHANNELS, n)))
        return np.linspace(0, n, k + 1).astype(int)

    def render(self):
        rows = self.psd_rows(RT, smooth=False)
        if not len(rows):
            return None
        n = rows.shape[-1]
        edges = self.plan(n)
        lin = units.db_to_lin(rows.astype(np.float64))
        # a channel's power: a density is per Hz, so times the bin width; a power bin holds what the window's noise
        # bandwidth does, which is more than its width
        df = self.source.fs / n
        density = units.is_density(self.unit) # type: ignore
        scale = df if density else df / self.bin_rbw(n)
        level = units.lin_to_db(np.add.reduceat(lin, edges[:-1], axis=1) * scale) # (frames, channels)
        unit = self.unit.removesuffix("/Hz") if density else self.unit # type: ignore
        if self.thr is None:
            self.thr = float(np.median(level) + 6.0) if self.threshold == "auto" else float(self.threshold) # type: ignore
        if self.counts is None or len(self.counts) != level.shape[1]:
            self.counts, self.mean, self.peak, self.frames = np.zeros(level.shape[1]), np.zeros(level.shape[1]), np.full(level.shape[1], -np.inf), 0
        assert self.counts is not None and self.mean is not None and self.peak is not None
        key = (self.source.epoch, self.source.seq)
        if key != self._key or not self.frames:
            self._key = key
            self.mean = (self.mean * self.frames + level.sum(axis=0)) / (self.frames + len(level))
            self.counts += (level > self.thr).sum(axis=0)
            self.peak = np.maximum(self.peak, level.max(axis=0))
            self.frames += len(level)
        mean, peak, counts = self.mean, self.peak, self.counts
        duty = 100.0 * counts / self.frames
        fmin, fmax = self.source.freq_range()
        step = (fmax - fmin) / len(duty)
        centres = fmin + (np.arange(len(duty)) + 0.5) * step
        order = np.argsort(duty)
        rows_t = [TableRow(f"C{i + 1}", [fmt_hz(float(centres[i])), f"{duty[i]:.1f}%", f"{mean[i]:.1f}", f"{peak[i]:.1f}"]) for i in range(len(duty))]
        frame = Frame([Axis(xmin=fmin, xmax=fmax, xfmt="freq", xlabel="Frequency", ymin=0.0, ymax=100.0, ylabel="Duty cycle (%)",
                            traces=[Trace(duty, centres, color=GREEN, name="duty cycle")],
                            markers=[Marker(float(centres[order[0]]), float(duty[order[0]]), "quietest", YELLOW)])],
                      title=self.TITLE, readout=[("Frames", str(self.frames)), ("Channels", f"{len(duty)} of {fmt_hz(step)}"),
                                                 ("Threshold", f"{self.thr:.1f} {unit}"), ("Mean duty", f"{duty.mean():.1f}%"),
                                                 ("Quietest", f"{fmt_hz(float(centres[order[0]]))}, {duty[order[0]]:.1f}%"),
                                                 ("Busiest", f"{fmt_hz(float(centres[order[-1]]))}, {duty[order[-1]]:.1f}%")])
        frame.table = Table(["Centre", "Duty", f"Mean ({unit})", f"Peak ({unit})"], rows_t)
        return frame
