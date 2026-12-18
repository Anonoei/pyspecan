"""Noise figure by the Y-factor method"""
import numpy as np

from ..measure import correction, noisefigure
from ..measure.units import db_to_lin
from .base import About, plot
from .frame import BLUE, GREEN, Axis, Frame, Trace
from .freq import FreqPlot
from .parse import enr_text, fmt_hz
from .settings import Setting, override, without
from .source import SWEPT

CAPTURES = ("hot", "cold", "cal hot", "cal cold")

@plot("Noise Figure")
class NoiseFigure(FreqPlot):
    """The noise figure and gain of what the receiver sees, from the noise power with a noise source on (hot) and off
    (cold). Each capture is the average of `average` blocks, taken when its button is pressed. To measure a device, capture
    the receiver alone first (cal hot, cal cold), then with the device in line (hot, cold): the receiver's own noise is
    taken out and the gain is read as well"""
    TITLE = "Noise Figure"
    CATEGORY = "Measurements"
    ABOUT = About(
        data="The noise power spectrum averaged over some blocks with a noise source on and off, and the receiver alone for a calibration",
        shows="The noise figure in dB against frequency (the device's, or the whole system's before a calibration), and its gain",
        use=("Measure an amplifier's or a receiver's noise figure and gain with a noise source",
             "See how a radio's noise figure changes across its band"),
        cost=0.06,
    )
    MARKERS = False
    LINK_DOMAIN = None
    ACTIONS = ("cal hot", "cal cold", "hot", "cold", "clear")
    SETTINGS = override(without(FreqPlot.SETTINGS, "unit", "cal_db", "ext_gain", "cal_source"),
        ref_level={"default": 10.0, "scope": "plot"}, scale_div={"default": 1.0, "scope": "plot"},
        vbw={"default": "auto", "auto": 20.0, "reset": False}, # a display smoothing: no reason to lose the captures
    ) + (
        Setting("enr", "Source ENR", "text", default="15.0", coerce=enr_text, hint="dB or CSV file", group="Measurement",
                help="the noise source's excess noise ratio in dB, or a CSV of 'frequency, dB' points (its calibration table)"),
        Setting("average", "Average", "int", default=20, min=1, max=100000, step=1, group="Measurement",
                help="blocks averaged into each capture"),
    )

    def reset(self):
        super().reset()
        self.captures: dict[str, tuple[np.ndarray, np.ndarray]] = {} # name -> (frequencies, mean linear power per bin)
        self._arm: list | None = None # [name, power sum, blocks taken, the block seq last taken]

    def level_key(self):
        return None

    def act(self, action):
        if action == "clear":
            self.captures.clear()
            self._arm = None
        elif action in CAPTURES:
            self._arm = [action, None, 0, -1]
        else:
            super().act(action)

    def take(self, n: int):
        """Add this block to the capture being taken, storing it when `average` blocks are in"""
        arm, src = self._arm, self.source
        if arm is None or arm[3] == src.seq:
            return
        rows = src.psd(SWEPT, self.window, "dB/Hz", 0.0, 0.0, nfft=n) # type: ignore
        if not len(rows):
            return
        arm[3] = src.seq
        lin = db_to_lin(rows).mean(axis=0)
        arm[1] = lin if arm[1] is None else arm[1] + lin
        arm[2] += 1
        if arm[2] >= int(self.average): # type: ignore
            self.captures[arm[0]] = (self.bin_freqs(n), arm[1] / arm[2])
            self._arm = None

    def on_grid(self, name: str, n: int) -> np.ndarray | None:
        """A capture on the current n bins, smoothed, NaN where it was not taken"""
        cap = self.captures.get(name)
        if cap is None:
            return None
        lin = np.interp(self.bin_freqs(n), cap[0], cap[1], left=np.nan, right=np.nan)
        return self.smooth(lin)

    def with_live(self, frame: Frame, live) -> Frame:
        """The newest block's noise spectrum under the result, to see the source switch it on and off while capturing"""
        if live is not None:
            ax = frame.axes[0]
            lo, hi = float(np.min(live)), float(np.max(live))
            pad = max(1.0, (hi - lo) * 0.1)
            frame.axes.append(Axis(xmin=ax.xmin, xmax=ax.xmax, xfmt="freq", ymin=lo - pad, ymax=hi + pad, ylabel="Noise (dB/Hz)",
                                   traces=[Trace(live, color=BLUE, name="live")]))
        return frame

    def enr_db(self, freqs):
        v = self.enr # type: ignore
        try:
            return float(v)
        except ValueError:
            return correction.load(v).at(freqs)

    def render(self):
        src = self.source
        n = self.plot_nfft()
        if not len(np.asarray(src.samples)):
            return None
        self.take(n)
        fmin, fmax = src.freq_range()
        freqs = self.bin_freqs(n)
        hot, cold = self.on_grid("hot", n), self.on_grid("cold", n)
        ch, cc = self.on_grid("cal hot", n), self.on_grid("cal cold", n)
        readout = [("Captured", ", ".join(k for k in CAPTURES if k in self.captures) or "nothing yet"),
                   ("RBW", fmt_hz(self.bin_rbw(n)))]
        if self._arm is not None:
            readout.insert(0, ("Capturing", f"{self._arm[0]}: {self._arm[2]} of {int(self.average)} blocks")) # type: ignore
        axes = [Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=0.0, ymax=10.0, ylabel="Noise figure (dB)")]
        frame = Frame(axes, title=self.TITLE, readout=readout)
        live = src.psd(SWEPT, self.window, "dB/Hz", 0.0, 0.0, nfft=n, last=True) # type: ignore
        live = np.asarray(live[-1]) if len(live) else None
        if hot is None or cold is None:
            readout.append(("Next", "capture " + " and ".join(k for k in ("hot", "cold") if k not in self.captures)
                            + " with the noise source " + ("on" if "hot" not in self.captures else "off")))
            return self.with_live(frame, live)
        have_cal = ch is not None and cc is not None
        if (ch is None) != (cc is None):
            readout.append(("Calibration", "needs both cal hot and cal cold: measuring the system, not the device"))
        r = noisefigure.measure(hot, cold, self.enr_db(freqs), ch if have_cal else None, cc if have_cal else None)
        nf = r.nf_db
        good = np.isfinite(nf)
        if not good.any():
            readout.append(("Noise figure", "none: the noise source does not raise the noise (check it is on and its ENR)"))
            return self.with_live(frame, live)
        btm, top = self.y_range(nf[good])
        ax = axes[0]
        ax.ymin, ax.ymax, ax.offscale = btm, top, self.offscale(nf[good], btm, top)
        ax.traces = [Trace(nf, name="nf")]
        k = int(np.nanargmin(nf))
        what = "Device NF" if have_cal else "System NF"
        readout += [(what, f"{np.nanmean(nf):.2f} dB mean, {nf[k]:.2f} dB at {fmt_hz(freqs[k])}"),
                    ("Y factor", f"{np.nanmean(r.y_db):.2f} dB mean")]
        if np.nanmean(r.y_db) < 1.0:
            readout.append(("Warning", "Y under 1 dB: the result is only as good as the source is above the noise"))
        if r.gain_db is not None and np.isfinite(r.gain_db).any():
            g = r.gain_db
            lo, hi = float(np.nanmin(g)), float(np.nanmax(g))
            pad = max(1.0, (hi - lo) * 0.2)
            frame.axes.append(Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=lo - pad, ymax=hi + pad, ylabel="Gain (dB)",
                                   traces=[Trace(g, color=GREEN, name="gain")]))
            readout.append(("Gain", f"{np.nanmean(g):.2f} dB mean"))
        elif have_cal:
            readout.append(("Gain", "none: the device's noise did not rise over the receiver's"))
        return self.with_live(frame, live)
