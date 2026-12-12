"""EMI Scan: a sweep over CISPR bands, and a final measurement with detectors and a dwell time on its strongest peaks"""
import math
from dataclasses import replace

import numpy as np

from ..measure import cispr, limits, peaks, units, windows
from ..utils.units import parse_ms
from .base import About, plot
from .frame import GREEN, RED, Marker, Table, TableRow, Trace
from .freq import to_psd
from .parse import fmt_hz, quantity
from .settings import Setting
from .sweep import Sweep, parse_segments


@quantity("time")
def dwell_text(value) -> str:
    """coerce for the dwell: a time above 0 (milliseconds, or with a unit like 1s)"""
    text = str(value).strip()
    if not parse_ms(text) > 0:
        raise ValueError(f"the dwell is above 0, not {text!r}")
    return text

MAX_SAMPLES = 1 << 23 # a dwell is cut to this many samples
LIMIT_NONE = "none"

@plot("EMI Scan")
class EmiScan(Sweep):
    """A pre-compliance emissions scan. The sweep runs over the CISPR bands (blank Segments: 150 kHz to 30 MHz on band B and
    30 MHz to 1 GHz on band C/D, through their 6 dB filters), a limit line is drawn on it, and the `final` action measures
    each of its strongest peaks properly: the radio is tuned to it and listens for the dwell time, and the peak, quasi-peak
    and average detectors read it. The results are listed with their margin to the limit. A scan is a screening and not a
    compliance measurement: the weighting and filters are approximations of the standard's, and the radio's front end is
    not a calibrated receiver's"""
    TITLE = "EMI Scan"
    CATEGORY = "Measurements"
    ACTIONS = ("final", "clear final")
    ABOUT = About(
        data="A sweep through CISPR filters; on the final measurement the radio tuned to each peak for the dwell time, the "
             "samples cut into frames, each read through the 6 dB filter, and the peak, quasi-peak and average of those readings",
        shows="The spectrum with the limit line, and for each peak its detector readings and margin to the limit",
        use=("Screen a product for radiated or conducted emissions before the lab",
             "Find which peaks are closest to the limit, and by how much, with the detectors the standard names"),
        cost=700.0,
    )
    SETTINGS = Sweep.SETTINGS + (
        Setting("limit", "Limit", "select", default=LIMIT_NONE, options=(LIMIT_NONE, *limits.LIMITS), group="Final",
                help="the standard's limit line (set the unit it names: dBuV, or dBuV/m with an antenna factor)"),
        Setting("margin", "Margin", "number", default=0.0, step=1, group="Final",
                help="dB added to the limit line: a negative number is a margin under it (6 dB, say)"),
        Setting("peaks", "Peaks", "int", default=6, min=1, max=100, group="Final", help="how many peaks the final measurement takes"),
        Setting("dwell", "Dwell", "text", default="200", coerce=dwell_text, hint="ms, or 1s", group="Final",
                help="how long the radio listens at each peak: milliseconds, or with a unit like 1s (the quasi-peak settles in about a second)"),
    )
    DEFAULT_SEGMENTS = "150k-30M:cispr-b;30M-1G:cispr-cd"

    def reset(self):
        super().reset()
        self.finals: list[dict] = []

    def ranges(self):
        if self.segments: # type: ignore
            return parse_segments(self.segments) # type: ignore
        segs = parse_segments(self.DEFAULT_SEGMENTS)
        lo, hi = self.source.tune_range() or (-math.inf, math.inf)
        held = [replace(s, start=max(s.start, lo), stop=min(s.stop, hi)) for s in segs if s.stop > lo and s.start < hi]
        return held or segs # none within reach: the radio says why

    def segmented(self) -> bool:
        return True

    def limit_line(self):
        """(points, unit, detector) of the limit chosen, None for none"""
        if self.limit == LIMIT_NONE: # type: ignore
            return None
        return limits.get(self.limit, self.margin) # type: ignore

    def act(self, action: str):
        if action == "clear final":
            self.finals = []
        elif action == "final":
            self.final()
        else:
            super().act(action)

    def dwell_s(self) -> float:
        return parse_ms(str(self.dwell)) / 1000.0 # type: ignore

    def final(self):
        """The final measurement of the strongest peaks of the latest sweep: tune to each, dwell, read the detectors"""
        if self.last is None or self._freqs is None:
            raise ValueError("sweep first: the final measurement takes the peaks of the latest sweep")
        if not self.source.can_sweep():
            raise ValueError("needs a live radio (-s live)")
        freqs, fs = self._freqs, self.source.fs
        order = peaks.find_peaks(self.last, int(self.peaks) * 8, excursion_db=6.0) # type: ignore
        chosen: list[float] = []
        for i in order: # strongest first, each apart from the ones taken by the filter bandwidth
            f = float(freqs[i])
            bw = cispr.band_for(f).bw6
            if all(abs(f - g) > bw for g in chosen):
                chosen.append(f)
            if len(chosen) >= int(self.peaks): # type: ignore
                break
        line = self.limit_line()
        results = []
        for f in chosen:
            band = cispr.band_for(f)
            if fs < 4 * band.bw6:
                raise ValueError(f"the sample rate {fmt_hz(fs)} is under 4 x the CISPR band {band.name} bandwidth {fmt_hz(band.bw6)}")
            results.append(self.read_peak(f, band, line))
        self.finals = results

    def read_peak(self, f: float, band, line) -> dict:
        fs = self.source.fs
        nfft = cispr.nfft(fs, band.bw6, self.window)
        hop = max(nfft // 4, 1) # overlapped, so the weighting sees frames well inside its time constants
        count = int(min(max(self.dwell_s() * fs, nfft * 8), MAX_SAMPLES))
        # not tuned onto the signal: a radio's DC offset (and its removal) sits at the middle of the band, so pysdrlib tunes fs/4 off
        # and shifts the samples back: the signal is at the middle of what comes, the spike a quarter of the band away
        ((_, x),) = self.source.sweep([f], count, offset=fs / 4.0)
        clipped = bool(self.source.swept_clipped())
        starts = np.arange(0, len(x) - nfft + 1, hop)
        frames = np.stack([x[s:s + nfft] for s in starts]) * windows.window(self.window, nfft)
        spectra = np.fft.fftshift(np.fft.fft(frames, axis=1), axes=1)
        rows = to_psd(spectra, fs, self.window, self.unit, *self.calibration())
        rbw = units.rbw(fs, nfft, windows.window(self.window, nfft))
        env = cispr.centre(rows, fs / nfft, band.bw6, rbw, units.is_density(self.unit)) + self.factor(np.array([f]))
        out: dict = {"freq": f, "band": band.name, **cispr.readings(env, hop / fs, f), "seconds": len(x) / fs, "clipped": clipped}
        if line is not None:
            pts, unit, det = line
            out["limit"] = float(np.interp(f, [a for a, _ in pts], [b for _, b in pts]))
            out["detector"] = det
            reading = out.get(det)
            out["margin"] = None if reading is None else out["limit"] - reading
            out["unit_ok"] = unit == self.unit
        return out

    def render(self):
        frame = super().render()
        ax = frame.axes[0]
        line = self.limit_line()
        if line is not None:
            pts, unit, det = line
            if unit == self.unit and ax.xmin is not None:
                ax.traces.append(Trace(np.array([b for _, b in pts]), np.array([a for a, _ in pts]), color=RED, name="limit"))
            else:
                frame.readout.append(("Limit", f"{self.limit} is in {unit}, this plot is in {self.unit}"))
        for r in self.finals:
            qp = "-" if r["quasi-peak"] is None else f"{r['quasi-peak']:.1f}"
            margin = ""
            if r.get("margin") is not None:
                margin = f", margin {r['margin']:+.1f} dB {'PASS' if r['margin'] >= 0 else 'FAIL'}"
            clipped = ", CLIPPED: lower the gain" if r["clipped"] else ""
            frame.readout.append((fmt_hz(r["freq"]), f"PK {r['peak']:.1f} QP {qp} AV {r['average']:.1f} {self.unit}{margin}{clipped}"))
            color = RED if r.get("margin") is not None and r["margin"] < 0 else GREEN
            ax.markers.append(Marker(r["freq"], r["peak"], f"{r['freq'] / 1e6:.3f}M", color))
        if self.finals and (frame.table is None or not frame.table.rows):
            frame.table = Table(["Frequency", "Peak", "Quasi-peak", "Average", "Limit", "Margin"], [
                TableRow(f"F{i + 1}", [fmt_hz(r["freq"]), f"{r['peak']:.1f}",
                                       "-" if r["quasi-peak"] is None else f"{r['quasi-peak']:.1f}", f"{r['average']:.1f}",
                                       f"{r['limit']:.1f}" if "limit" in r else "-",
                                       "-" if r.get("margin") is None else f"{r['margin']:+.1f}"])
                for i, r in enumerate(self.finals)])
        return frame
