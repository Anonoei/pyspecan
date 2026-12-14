"""Floor Trend: the noise floor of each block followed over time, and how fast it drifts"""
from collections import deque

import numpy as np

from .. import settings
from ..measure.dual import mean_db
from .base import About, plot
from .frame import BLUE, GREEN, LINE, RED, YELLOW, Axis, Frame, Marker, Trace, fmt_time
from .freq import FreqPlot
from .settings import Setting, parse_time
from .source import RT


@plot("Floor Trend")
class FloorTrend(FreqPlot):
    """The noise floor of every block against time: a low percentile of the block's spectrum (`Percentile`: 10 is below the
    signals and the noise's own ripple, 50 is the median), with the block's median and peak beside it. It shows temperature and gain
    drift, an AGC pumping, or a noise source switching on, and the readout gives the drift in dB per minute"""
    TITLE = "Floor Trend"
    MARKERS = False # not a level against frequency: what markers measure
    CATEGORY = "Time-frequency"
    FEATURES = frozenset({LINE})
    ABOUT = About(
        data="Each block's RT spectrum, averaged, reduced to its floor (a low percentile of the bins), median and peak",
        shows="Those three levels against time, the newest at the right, and the floor's drift in dB per minute",
        use=("Watch a receiver warm up or its gain drift", "See an AGC or an interferer lift the floor", "Check that a noise measurement was taken on a steady floor"),
        cost=0.45,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("percentile", "Percentile", "number", default=10.0, min=1.0, max=50.0, step=1, group="Floor", help="the share of bins below the floor"),
        Setting("depth", "History", "int", default=300, min=10, max=10000, group="Floor", reset=True, hint="blocks"),
    )

    def reset(self):
        super().reset()
        self._log: deque = deque(maxlen=self.depth) # (time, floor, median, peak)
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
        self._t += self.stream_step()
        if self._log.maxlen != int(self.depth): # type: ignore
            self._log = deque(self._log, maxlen=int(self.depth)) # type: ignore
        self._log.append((self._t, float(np.percentile(y, float(self.percentile))), float(np.median(y)), float(y.max()))) # type: ignore

    def render(self):
        self._add()
        if not self._log:
            return None
        a = np.array(self._log)
        t = a[:, 0] - a[-1, 0]
        long = len(a) > 2 and t[-1] - t[0] >= settings.floortrend.MIN_SPAN # a fit over a fraction of a second is the noise of the blocks, not a drift
        drift = float(np.polyfit(t, a[:, 1], 1)[0] * 60.0) if long else None
        lo, hi = float(a[:, 1].min()), float(a[:, 3].max())
        pad = max(2.0, 0.1 * (hi - lo))
        x0 = float(t[0]) if t[0] < 0 else -1.0
        age = min(parse_time(self.time_cursor), max(0.0, float(-t[0]))) # type: ignore # (clamped to what there is)
        j = int(np.argmin(np.abs(t + age)))
        axis = Axis(xmin=x0, xmax=0.0, ymin=lo - pad, ymax=hi + pad, xfmt="time", xlabel="Time", ylabel="Level (dB)",
                    traces=[Trace(a[:, 3], t, color=BLUE, name="peak"), Trace(a[:, 2], t, color=GREEN, name="median"), Trace(a[:, 1], t, color=YELLOW, name="floor")],
                    markers=[Marker(-age, 0.0, "cursor", RED, "vline", edit="time_cursor")])
        readout = [("Floor", f"{a[-1, 1]:.2f} dB"), ("Median", f"{a[-1, 2]:.2f} dB"), ("Peak", f"{a[-1, 3]:.2f} dB"),
                   ("Floor range", f"{a[:, 1].min():.2f} to {a[:, 1].max():.2f} dB over {fmt_time(float(a[-1, 0] - a[0, 0]))}"), ("Cursor", f"{fmt_time(age)} ago: floor {a[j, 1]:.2f}, median {a[j, 2]:.2f}, peak {a[j, 3]:.2f} dB"), ("Floor drift", f"{drift:+.3f} dB/min" if drift is not None else f"needs {settings.floortrend.MIN_SPAN:g} s of history")]
        return Frame([axis], title=self.TITLE, readout=readout)
