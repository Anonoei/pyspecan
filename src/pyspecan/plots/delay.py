"""Cross Delay: the delay between two receivers' samples of one signal, and from it the path difference and the angle of arrival"""
import numpy as np

from ..measure import crossdelay
from .base import About, Plot, plot
from .frame import GREEN, YELLOW, Axis, Frame, Marker, Trace, fmt_time
from .settings import Setting

OVERSAMPLE = 8 # points a sample in the correlation: a delay between samples is found at its place
MAX_SAMPLES = 1 << 14
PEAK_RATIO = 4.0 # a peak below this many times the rest of the correlation is not a delay


@plot("Cross Delay")
class CrossDelay(Plot):
    """The delay between the second receiver and the first: the cross correlation of the two, drawn around zero lag with its peak
    marked and refined to a fraction of a sample. `phat` whitens the cross spectrum so a wideband signal gives a sharp peak;
    off, it is the plain correlation (a narrow signal broadens it). For two channels of one radio (`--pair`, same clock) or two
    radios on a shared clock (`--device-b`) the delay is a path difference, c times it, and with the antenna `Spacing` an angle of arrival.
    Only meaningful when both receivers sample at the same instants: two radios without a shared clock give a delay that wanders"""
    TITLE = "Cross Delay"
    CATEGORY = "Measurements"
    NEEDS_RADIO = True # a source that can have two channels
    ABOUT = About(
        data="The block's samples of both receivers (needs a pair: --pair N or --device-b): their cross correlation by FFT, the peak refined by a parabola",
        shows="The correlation against lag around zero with the peak marked; the delay, the path difference and (with the antenna spacing) the angle of arrival",
        use=("Measure the delay between two antennas of one radio, and the direction a signal comes from", "Check that two receivers started on the same instant (or by how much they differ)",
             "Find the delay of a cable or a path between two receivers"),
        cost=2.5,
    )
    SETTINGS = (
        Setting("phat", "Phase transform", "check", default=True, group="Delay", help="whiten the cross spectrum: a sharp peak for a wideband signal, whatever its spectrum"),
        Setting("span", "Lag span", "int", default=32, min=4, max=4096, group="Delay", help="samples either side of zero shown and searched for the peak"),
        Setting("spacing", "Antenna spacing", "number", default=0.0, min=0.0, max=1000.0, step=0.01, group="Direction",
                help="metres between the two antennas: with it the delay is an angle of arrival (0: not shown)"),
    )

    def render(self):
        src = self.source
        if not src.paired:
            return Frame([Axis()], title=self.TITLE, readout=[("Cross delay", "needs a second receiver: a second channel (the Radio controls, or --pair N) or a second radio (--device-b)")])
        a, b = np.asarray(src.samples), np.asarray(src.model.samples_b)
        n = min(1 << (min(len(a), len(b)).bit_length() - 1), MAX_SAMPLES) # a power of two: the transforms are fast
        if n < 64:
            return None
        lags, r = crossdelay.correlation(a[:n], b[:n], bool(self.phat), OVERSAMPLE) # type: ignore
        span = int(min(self.span, n // 2 - 2)) # type: ignore
        lag, height, ratio = crossdelay.peak(lags, r, span)
        fs = src.fs
        keep = np.abs(lags) <= span
        x, y = lags[keep] / fs, r[keep] / max(float(r.max()), 1e-300)
        found = ratio >= PEAK_RATIO
        marks = [Marker(lag / fs, height / max(float(r.max()), 1e-300), "peak", YELLOW)] if found else []
        axis = Axis(xmin=float(x[0]), xmax=float(x[-1]), ymin=0.0, ymax=1.1, xfmt="time", xlabel="Lag (the second receiver after the first)",
                    ylabel="Correlation (of the peak)", traces=[Trace(y, x, color=GREEN, name="correlation")], markers=marks)
        readout = [("Peak ratio", f"{ratio:.1f} times the rest" + ("" if found else " (no delay: nothing in common, or beyond the span)")), ]
        if found:
            d = lag / fs
            readout.insert(0, ("Delay", f"{lag:+.3f} samples, {fmt_time(abs(d))} {'after' if d >= 0 else 'before'}"))
            readout.append(("Path difference", f"{crossdelay.C * d:+.3f} m"))
            if float(self.spacing) > 0: # type: ignore
                ang = crossdelay.angle(d, float(self.spacing)) # type: ignore
                readout.append(("Angle of arrival", f"{ang:+.1f} deg from broadside" if ang is not None else f"none: the delay is longer than {float(self.spacing):g} m of path allows")) # type: ignore
        return Frame([axis], title=self.TITLE, readout=readout)
