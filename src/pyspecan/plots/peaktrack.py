"""Peak Track: the strongest peaks of each block followed over time, as frequency and level against time and a table of them"""
from collections import deque

import numpy as np

from ..measure import peaks
from ..measure.dual import mean_db
from .base import About, plot
from .frame import BLUE, GREEN, LINE, RED, SCATTER, YELLOW, Axis, Frame, Marker, Table, TableRow, Trace, fmt_time
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import Setting, parse_time
from .source import RT

RANK_COLORS = (YELLOW, GREEN, BLUE, RED)


@plot("Peak Track")
class PeakTrack(FreqPlot):
    """The strongest `Peaks` peaks of each block (an RT spectrum, a parabola through the top three bins for the frequency),
    kept for `History` blocks and drawn as frequency against time and level against time, one color for each rank, with the latest
    in a table. A drifting carrier is a slanted line, a hopper steps, a signal that came and went is a run of points"""
    TITLE = "Peak Track"
    MARKERS = False # not a level against frequency: what markers measure
    CATEGORY = "Time-frequency"
    FEATURES = frozenset({LINE, SCATTER})
    ABOUT = About(
        data="Each block's RT spectrum, its strongest peaks that stand out by the excursion, their frequencies refined and kept as a history",
        shows="Frequency against time and level against time of the strongest peaks (one color for each rank, the newest at the right), "
              "and a table of the newest",
        use=("Follow a drifting or hopping carrier", "See how many signals there are and when they were there", "Log peaks against time"),
        cost=0.7,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("peaks", "Peaks", "int", default=3, min=1, max=4, group="Peaks", reset=True, help="how many peaks of each block are followed"),
        Setting("excursion", "Excursion", "number", default=10.0, min=1.0, max=60.0, step=1, group="Peaks",
                help="dB a peak must stand above what is around it"),
        Setting("depth", "History", "int", default=200, min=10, max=5000, group="Peaks", reset=True, hint="blocks"),
    )

    def reset(self):
        super().reset()
        self._log: deque = deque(maxlen=self.depth) # (time, [(freq, level)]) oldest first
        self._t = 0.0
        self._key = None

    def _add(self):
        src = self.source
        key = (src.epoch, src.seq)
        if key == self._key:
            return
        self._key = key
        rows = self.psd_rows(RT, smooth=False)
        if not len(rows):
            return
        y = mean_db(rows)
        f = np.asarray(self.bin_freqs(len(y)))
        found = []
        for i in peaks.find_peaks(y, int(self.peaks), excursion_db=float(self.excursion)): # type: ignore
            frac, level = peaks.interp(y, int(i))
            found.append((float(f[0] + frac * (f[1] - f[0])), float(level)))
        self._t += self.stream_step()
        if self._log.maxlen != int(self.depth): # type: ignore
            self._log = deque(self._log, maxlen=int(self.depth)) # type: ignore
        self._log.append((self._t, found))

    def render(self):
        self._add()
        if not self._log:
            return None
        now = self._t
        fmin, fmax = self.source.freq_range()
        freq_traces, level_traces = [], []
        for rank in range(int(self.peaks)): # type: ignore
            pts = [(t - now, p[rank]) for t, p in self._log if len(p) > rank]
            if not pts:
                continue
            t, fl = np.array([a for a, _ in pts]), np.array([b for _, b in pts])
            color = RANK_COLORS[rank % len(RANK_COLORS)]
            freq_traces.append(Trace(fl[:, 0], t, color=color, kind=SCATTER, name=f"f{rank + 1}", width=2.5))
            level_traces.append(Trace(fl[:, 1], t, color=color, kind=SCATTER, name=f"l{rank + 1}", width=2.5))
        t0 = min(0.0, self._log[0][0] - now)
        t0 = t0 if t0 < 0 else -1.0
        levels = [lv for _, p in self._log for _, lv in p]
        lo, hi = (min(levels), max(levels)) if levels else (-100.0, 0.0)
        pad = max(3.0, 0.1 * (hi - lo))
        age = min(parse_time(self.time_cursor), now - self._log[0][0]) # type: ignore # (clamped to what there is)
        cursor = [Marker(-age, 0.0, "cursor", RED, "vline", edit="time_cursor")]
        axes = [Axis(xmin=t0, xmax=0.0, ymin=fmin, ymax=fmax, xfmt="time", yfmt="freq", ylabel="Frequency", traces=freq_traces, markers=cursor),
                Axis(xmin=t0, xmax=0.0, ymin=lo - pad, ymax=hi + pad, xfmt="time", xlabel="Time", ylabel="Level (dB)", traces=level_traces, markers=list(cursor))]
        rows = []
        for t, found in list(self._log)[::-1][:12]:
            for rank, (freq, level) in enumerate(found):
                rows.append(TableRow("", [fmt_time(t - now) if t != now else "now", str(rank + 1), fmt_hz(freq), f"{level:.1f}"]))
        newest = self._log[-1][1]
        readout = [("Blocks", f"{len(self._log)}, {fmt_time(now - self._log[0][0])}"), ("Peaks now", str(len(newest)))]
        then = min(self._log, key=lambda e: abs(now - e[0] - age))[1]
        readout.append(("Cursor", f"{fmt_time(age)} ago: " + (", ".join(f"{fmt_hz(fr)} {lv:.1f} dB" for fr, lv in then) or "no peaks")))
        if newest:
            readout.append(("Strongest", f"{fmt_hz(newest[0][0])}, {newest[0][1]:.1f} dB"))
        return Frame(axes, title=self.TITLE, readout=readout, table=Table(["Time", "Rank", "Frequency", "Level (dB)"], rows))
