"""Shared pieces of the frequency domain plots"""
from dataclasses import replace

import numpy as np

from .. import settings
from ..measure import correction, detector, units, windows
from ..measure.windows import WindowLUT
from ..utils.notes import asked_note
from ..utils.vbw import vbw_rows
from .base import Plot
from .frame import Frame
from .parse import fmt_hz, hz, rbw_text, ref_level, vbw_value
from .settings import Setting, by_key
from .source import SWEPT


def to_psd(spectra: np.ndarray, fs: float, window: str = "blackman", unit: str = "dB/Hz", cal_db: float = 0.0, ext_gain_db: float = 0.0) -> np.ndarray:
    """(k, nfft) complex spectra of x * `window` -> dB in `unit`, corrected for the window's power"""
    return units.scale(spectra, fs, windows.window(window, spectra.shape[-1]), unit, cal_db, ext_gain_db)



def noise_floor(levels: np.ndarray) -> float:
    """The noise floor of `levels` (finite): their 5th percentile, over an even subsample of a large set. Levels over 200 dB
    under the highest are left out: they are a silent block held by a min hold, not noise, and would take the axis with them"""
    v = levels.ravel()
    v = v[v > v.max() - 200]
    if v.size > settings.measure_peaks.FLOOR_SAMPLE:
        v = v[:: v.size // settings.measure_peaks.FLOOR_SAMPLE]
    return float(np.percentile(v, 5))


def auto_top(peak: float, floor: float, div: float, divs: int = 10) -> float:
    """The top of a `divs` division level axis of `div` each that shows levels of this `peak` and noise `floor`
    (`noise_floor`): a division over the peak, on a whole division, when that keeps the floor half a division off the bottom; else as high
    as keeps it there (on a division when that still clears the peak by half of one). The floor is always on screen:
    a peak too far over it to fit the divisions goes over the top (a larger scale shows both)"""
    want = float(np.ceil((peak + div) / div) * div)
    most = floor - 0.5 * div + divs * div # the highest top that keeps the floor on screen
    if want <= most:
        return want
    on_div = float(np.floor(most / div) * div)
    return on_div if on_div >= peak + 0.5 * div or most < peak + 0.5 * div else most


class FreqPlot(Plot):
    """Plots with a frequency axis and a ref level / scale per division

    Plots that show a dB trace carry markers (MARKERS): they set `self.last`, the latest
    unsmoothed trace, and call `apply_markers(frame)` with the frame they built.
    """
    MARKERS = True
    LINK_DOMAIN = "spectrum"
    SETTINGS = (
        Setting("ref_level", "Ref level", "text", default="auto", coerce=ref_level, hint="auto", help="ref level (number or 'auto')",
                group="Level", scope="link"),
        Setting("scale_div", "Scale / div", "number", default=10.0, min=0.0001, step=1, help="scale per division",
                group="Level", scope="link"),
        Setting("unit", "Unit", "select", default="dB/Hz", options=units.UNITS, reset=True, help="level unit",
                group="Level", scope="link"),
        Setting("rbw", "RBW", "text", default="auto", coerce=rbw_text, hint="auto", reset=True, help="resolution bandwidth: 'auto' "
                "follows the FFT size, a frequency like 3k gives this plot the FFT size nearest it (a power of two) for its window",
                group="Processing", scope="plot"),
        Setting("vbw", "VBW", "text", default="auto", auto=10.0, coerce=vbw_value, reset=True, hint="auto, bins or Hz",
                help="video bandwidth: a number of bins (0: off), or a bandwidth like 3k, which each plot turns into bins of its own FFT",
                group="Processing", scope="link"),
        Setting("window", "Window", "select", default="blackman", options=tuple(WindowLUT), reset=True, help="FFT window function",
                group="Processing", scope="link"),
    )

    def __init__(self, source, **kwargs):
        from .markers import MarkerSet  # markers import this module
        self.own_markers = MarkerSet()
        self.last: np.ndarray | None = None # the latest full resolution trace
        self.marker_values: dict = {}
        super().__init__(source, **kwargs)

    @property
    def markers(self):
        """The link's shared markers while linked, each member measures them on its own trace"""
        return self.link.markers if self.link is not None and self.link.markers is not None else self.own_markers

    def reset(self):
        self._auto = None # resolved level while ref_level is "auto", and what it was resolved for (level_key)
        self._auto_key = None
        self.last = None

    def changed(self, key):
        if key in ("ref_level", "scale_div"): # an auto level fits the divisions: other divisions, fit again
            self._auto = None
            if self.link is not None:
                self.link.auto = None

    def smooth(self, psd: np.ndarray) -> np.ndarray:
        """`psd` ((n,) or (k, n)) smoothed by the vbw"""
        bins = self.vbw_bins()
        return vbw_rows(psd, bins) if bins > 0 and len(psd) else psd

    def vbw_bins(self) -> float:
        """The VBW in bins of this plot's spectrum: as given, or a bandwidth over the width of a bin (so linked plots
        with different RBWs smooth by the same bandwidth)"""
        v = self.vbw # type: ignore
        if v == "auto":
            setting = by_key(self.SETTINGS, "vbw")
            v = setting.auto if setting is not None and setting.auto is not None else 0.0 # what this plot's auto stands for: its own smoothing
        if isinstance(v, str):
            return hz(v, 0) / (self.source.fs / self.plot_nfft())
        return float(v)

    def psd_rows(self, mode: str = SWEPT, smooth: bool = True, last: bool = False) -> np.ndarray:
        """(k, nfft) psd of the frames in this tick's block (swept: back to back, rt: overlapped), smoothed by the vbw.
        `last`: only the newest frame, which costs one transform instead of k. Not smoothed, the rows are shared with
        the other plots this tick and read-only"""
        cal, ext = self.calibration()
        n = self.plot_nfft()
        psd = self.source.psd(mode, self.window, self.unit, cal, ext, nfft=n, last=last, flat=self.flat_corr) # type: ignore
        if self.has_factor():
            psd = psd + np.asarray(self.factor(self.bin_freqs(n))).astype(psd.dtype) # a copy: the rows are shared and read-only
        return self.smooth(psd) if smooth else psd

    def has_factor(self) -> bool:
        return self.unit == "dBuV/m" or bool(self.transducer and self.unit in units.LEVEL_OFFSET) # type: ignore

    def factor(self, freqs) -> np.ndarray | float:
        """dB added to the level at each frequency in `freqs`: the antenna factor table for dBuV/m, and the transducer table
        (a cable's loss, a filter) for any calibrated unit"""
        total: np.ndarray | float = 0.0
        if self.unit == "dBuV/m":
            if not self.antenna: # type: ignore
                raise ValueError("dBuV/m needs an antenna factor: set Antenna to a CSV of 'frequency, dB' points")
            total = correction.load(self.antenna).at(freqs) # type: ignore
        if self.transducer and self.unit in units.LEVEL_OFFSET: # type: ignore
            total = total + correction.load(self.transducer).at(freqs) # type: ignore
        return total

    def calibration(self) -> tuple[float, float]:
        """(cal_db, ext_gain) this tick: the radio's own level calibration when it has one (see Source.calibration)"""
        return self.source.calibration(self.cal_db, self.ext_gain, self.cal_source) # type: ignore

    # --- measurement helpers --- #
    def plot_nfft(self) -> int:
        """The FFT size this plot transforms with: the model's, or with an RBW set the power of two nearest it. It
        asks the source for it, so the block read is long enough for a frame"""
        nfft = self.source.nfft if self.rbw == "auto" else units.nfft_for_rbw(self.source.fs, hz(self.rbw, 0), self.window) # type: ignore
        self.source.want(nfft)
        return nfft

    def bin_rbw(self, nfft: int | None = None) -> float:
        """The resolution bandwidth of an `nfft` point spectrum of this plot [Hz] (its own FFT size by default)"""
        nfft = nfft or self.plot_nfft()
        return units.rbw(self.source.fs, nfft, windows.window(self.window, nfft))

    def selected_band(self) -> tuple[float, float] | None:
        """(center, width) [Hz] of the band selected for every plot (the globals `dsp_freq` / `dsp_bw`) when there is one
        and it is inside the span: what a plot without a band of its own measures"""
        g = self.globals # type: ignore # (without rpps there is no selection)
        f, bw = hz(g.get("dsp_freq", ""), float("nan")), hz(g.get("dsp_bw", ""), float("nan"))
        if not (np.isfinite(f) and bw > 0) or abs(f - self.source.cf) + bw / 2 > self.source.fs / 2:
            return None
        return f, bw

    def bin_freqs(self, n: int) -> np.ndarray:
        """Frequency of each bin of a centered n point spectrum"""
        fmin, _ = self.source.freq_range()
        return fmin + np.arange(n) * (self.source.fs / n)

    def reduced(self, y: np.ndarray, points: int, mode: str = "peak") -> tuple[np.ndarray | None, np.ndarray]:
        """`y` (one value per bin) through the detector, with the frequency of each group's center.
        x is None when nothing was reduced (one point per bin, see Trace)"""
        n = len(y)
        x, out = detector.reduce(y, points, mode)
        if len(out) >= n:
            return None, out
        return self.bin_freqs(n)[0] + x * (self.source.fs / n), out

    def density_lin(self, y_db: np.ndarray) -> np.ndarray:
        """Trace in the plot's unit -> linear power per Hz, so integrating over frequency gives power. One trace, or
        rows of them (the last axis is the bins)"""
        lin = units.db_to_lin(y_db)
        if not units.is_density(self.unit):
            lin = lin / self.bin_rbw(y_db.shape[-1])
        return lin

    def flatten(self, db: np.ndarray, fs: float) -> np.ndarray:
        """`db` (bins on the last axis) at `fs` with the receiver's response taken out, as `psd_rows` does, for spectra a
        plot transformed itself"""
        gain = self.source.flat_gain(fs, db.shape[-1]) if self.flat_corr else None # type: ignore
        return db if gain is None else db - gain.astype(db.dtype)

    def rbw_readout(self, n: int | None = None) -> list[tuple[str, str]]:
        """The RBW in use, and what was asked for when the FFT size (a power of two) could not give it"""
        got = self.bin_rbw(n)
        text = fmt_hz(got)
        note = self.notes(n).get("rbw")
        if note:
            text += f" ({note.split(',')[0]})"
        return [("RBW", text)] + self.cal_readout()

    def notes(self, n: int | None = None) -> dict[str, str]:
        """The RBW asked for against the one the FFT size gives (a power of two): `asked 3 kHz, got 3.05 kHz`"""
        rbw = getattr(self, "rbw", "auto") # a plot of this family without the setting has no note
        asked = 0.0 if rbw == "auto" else hz(rbw, 0)
        note = asked_note(asked, self.bin_rbw(n), fmt_hz) if asked else None
        return {"rbw": note} if note else {}

    def readout_calibration(self) -> dict | None:
        """The level calibration of what this plot's levels were measured with (see Sink.level_calibration)"""
        return self.source.level_calibration()

    def cal_readout(self) -> list[tuple[str, str]]:
        """Where a calibrated unit's levels come from (the radio's own table or the manual Cal), its accuracy, and a
        warning when the strongest bin is above the unit's `max_input_dbm`. Nothing for the uncalibrated units"""
        if self.unit not in units.LEVEL_OFFSET:
            return []
        cal = self.readout_calibration() if self.cal_source == "auto" else None # type: ignore
        own = cal is not None and cal["offset"] is not None
        out = [("Cal", "radio" if own else "manual")]
        if self.unit == "dBuV/m":
            out.append(("Antenna", self.antenna_note(self.antenna)))
        if self.transducer: # type: ignore
            out.append(("Transducer", self.antenna_note(self.transducer)))
        if own and cal["accuracy"] is not None: # type: ignore
            out[0] = ("Cal", f"radio, ±{cal['accuracy']:.2g} dB") # type: ignore
        top = None if cal is None else cal["max_input_dbm"]
        if top is not None and self.last is not None and len(self.last) and not units.is_density(self.unit):
            peak = float(np.max(self.last - self.factor(self.bin_freqs(len(self.last))))) - units.LEVEL_OFFSET[self.unit]
            if peak > top:
                out.append(("Overload", f"{peak:.1f} dBm is above the input limit {top:.1f} dBm"))
        return out

    def antenna_note(self, path: str) -> str:
        """A correction table in use, and a warning when the span goes beyond its points (it is held at the ends)"""
        table = correction.load(path)
        lo, hi = self.source.freq_range()
        note = f"{len(table.freq)} points, {fmt_hz(table.span()[0])} to {fmt_hz(table.span()[1])}"
        return note if table.covers(lo, hi) else note + " (the span goes beyond them: held at the ends)"

    def leave_link(self, link, last: bool):
        super().leave_link(link, last)
        if link.markers is not None:
            self.own_markers = link.markers if last else link.markers.copy()
        if link.auto is not None:
            self._auto, self._auto_key = link.auto, link.auto_key

    def marker_context(self):
        """What the markers measure: the latest trace and what they may know of this plot"""
        from .markers import Context  # markers import this module
        trace = self.last
        if trace is None:
            raise ValueError("no trace yet: step or play first")
        return Context(trace, self.bin_freqs(len(trace)), self.source.fs, self.source.cf, self.unit, self.bin_rbw, self.density_lin,
                       shown=getattr(self, "last_shown", None), source=self.source, globals=self.globals)

    def marker_action(self, mid: str, action: str):
        """Run marker `mid`'s action (a peak marker's next peak) on the latest trace"""
        if self.last is None:
            raise ValueError("no trace yet: step or play first")
        self.markers.act(mid, action, self.marker_context())

    def apply_markers(self, frame: Frame):
        """Add the markers' marks, bands and table to the frame's first axis, fitted to what the axis shows: on an image
        (no levels) a marker is a vertical line; in 3d the boxes have no level to reach (y is age) and a surface draws no
        points (the table has them). What they measured stays in `marker_values` ({"M1 level": (value, unit)})"""
        if self.last is None:
            return
        marks, bands, traces, table, self.marker_values = self.markers.evaluate(self.marker_context())
        ax = frame.axes[0]
        if ax.image is not None:
            marks = [replace(m, y=0.0, kind="vline") if m.kind == "point" else m for m in marks
                     if m.kind != "hline" or ax.ymin is not None] # a level needs a level axis
        if ax.projection == "3d":
            bands = [replace(b, ylo=None, yhi=None) for b in bands]
            if ax.surface is not None:
                marks = []
        if ax.image is not None or ax.projection == "3d":
            traces = [] # a line at a level needs a level axis
        ax.markers += marks
        ax.bands += bands
        ax.traces += traces
        frame.table = table

    def resolve_ref(self, values) -> float:
        """The numeric ref level. "auto" is resolved from the first data seen (`auto_top`: the peak a division under
        the top, the noise floor always on screen); it then holds still, rising when a peak goes over the top (a max
        hold climbing) as far as the floor allows, and fitting again when the floor goes under the bottom. A change of
        ref level or scale fits it again"""
        if self.ref_level != "auto":
            return self.ref_level
        values = np.asarray(values)
        finite = values[np.isfinite(values)]
        key = self.level_key()
        link = self.link if self.link is not None and (self.link.auto is None or self.link.auto_key == key) else None # shared
        held = (link.auto if link is not None else self._auto if self._auto_key == key else None)
        div = float(self.scale_div) # type: ignore
        if not finite.size:
            if held is not None:
                return held
            peak, floor = 0.0, 0.0
        else:
            peak, floor = float(finite.max()), noise_floor(finite)
            if link is not None:
                peak, floor = link.extremes(self, (key, getattr(self, "unit", None)), peak, floor)
        if held is not None:
            floor_off = floor < held - 10 * div # the floor went under the bottom: fit again, lower too
            if not floor_off and not peak > held:
                return held
        # a link's members share one level, fitted to all of their peaks and floors when their levels compare
        auto = auto_top(peak, floor, div) if finite.size else div
        if held is not None and peak > held and not floor < held - 10 * div:
            auto = max(auto, held) # a peak over the top raises it, as far as the floor allows: it never lowers it
        if link is not None:
            link.auto, link.auto_key = auto, key
        else:
            self._auto, self._auto_key = auto, key
        return auto

    def level_key(self) -> int | None:
        """What decides whether another plot's levels compare with this one's: a density does whatever the RBW, a
        power reads higher with a wider one, so plots linked with different RBWs each find their own auto ref level"""
        unit = getattr(self, "unit", None) # (FFT has none)
        return None if unit is not None and units.is_density(unit) else self.plot_nfft()

    def y_range(self, values) -> tuple[float, float]:
        top = self.resolve_ref(values)
        return top - 10*self.scale_div, top

    @staticmethod
    def offscale(values, btm, top) -> str | None:
        if np.all(values < btm):
            return "below"
        if np.all(values > top):
            return "above"
        return None
