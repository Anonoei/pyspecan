"""Bearing: the direction a signal comes from, from the phase between two antennas (the two channels of a radio, or two radios on a shared clock)"""
from collections import deque

import numpy as np

from .. import settings
from ..measure import bearing as measure
from .base import About, Plot, plot
from .frame import GREEN, IMAGE, LINE, YELLOW, Axis, Frame, Image, Marker, Trace
from .parse import fmt_hz, freq_text, hz
from .settings import SETTING_CMAP, Setting
from .source import SWEPT


@plot("Bearing")
class Bearing(Plot):
    """The direction of a signal: the two receivers' cross spectrum, scanned over angles (a delay-and-sum beamformer on the carrier's
    phase), drawn as the power against the angle off broadside (the line at right angles to the antennas' baseline) with the peak
    marked, and over time as a waterfall. The bins used are the ones standing `SNR` over the floor (in the band, if one is set), so a
    signal is read where it is, not where the noise is. Two antennas can not tell front from behind: the bearing is -90 to 90 degrees.
    The receivers have a phase of their own between them: **calibrate** (with a signal at a known bearing, `cal_angle`) stores it.
    Over half a wavelength of spacing the same phase is more than one angle, and the plot says so"""
    TITLE = "Bearing"
    CATEGORY = "Measurements"
    NEEDS_RADIO = True # a source that can have two channels
    FEATURES = frozenset({LINE, IMAGE})
    ACTIONS = ("calibrate",)
    ABOUT = About(
        data="Both receivers' frames through a window: their averaged cross spectrum at the bins standing over the floor, turned by the "
             "phase each angle would give at each bin's frequency (antenna spacing) and summed",
        shows="Power against the angle off broadside (0 dB at the peak) with the peak marked, and the last sweeps of it as a waterfall "
              "(angle across, time down); the bearing, the beam's width, the coherence of the two channels",
        use=("Find the direction of a transmitter with two antennas (a B210's two channels, or two radios on a shared clock)",
             "Follow a moving or hopping signal's bearing over time", "Check an antenna pair's phase before trusting it (calibrate on a known bearing)"),
        cost=4.0,
    )
    SETTINGS = (
        Setting("spacing", "Antenna spacing", "number", default=0.0, min=0.0, max=1000.0, step=0.01, group="Direction",
                help="metres between the two antennas (their centres); 0: not set. Half a wavelength or less has one bearing for each phase"),
        Setting("freq", "Freq", "text", default="", coerce=freq_text, hint="whole span", group="Direction",
                help="the signal's frequency: only the bins around it are used (blank: any bin that stands out)"),
        Setting("bw", "Bandwidth", "text", default="", coerce=freq_text, hint="whole span", group="Direction",
                help="the width around the frequency (blank: the whole span, or ten bins around a frequency)"),
        Setting("snr", "SNR (dB)", "number", default=6.0, min=0.0, max=120.0, step=1, group="Direction",
                help="bins this far over the floor (the median) are used: the rest hold no signal to take a phase of"),
        Setting("phase_offset", "Phase offset (deg)", "number", default=0.0, min=-360.0, max=360.0, step=1, group="Calibration",
                help="the second receiver's own phase ahead of the first's, from `calibrate`"),
        Setting("cal_angle", "Calibration bearing", "number", default=0.0, min=-90.0, max=90.0, step=1, group="Calibration",
                help="the bearing of the signal `calibrate` is done on (0: straight ahead, from the line at right angles to the antennas)"),
        Setting("step", "Angle step", "number", default=0.5, min=0.1, max=5.0, step=0.1, group="Display", advanced=True,
                help="degrees between the points of the scan"),
        Setting("history", "History", "int", default=64, min=0, max=512, group="Display", help="scans kept as a waterfall under the plot (0: none)"),
        SETTING_CMAP,
    )

    def reset(self):
        self._rows: deque = deque(maxlen=max(1, int(self.history))) # type: ignore
        self._cross: measure.Cross | None = None # what `calibrate` works on
        self._block = None
        self.bearing: float | None = None

    def changed(self, key):
        super().changed(key)
        if key in ("history", "step", "spacing", "freq", "bw", "snr", "phase_offset"):
            self._rows = deque(maxlen=max(1, int(self.history))) # type: ignore # the old rows are of other settings

    def act(self, action):
        if action != "calibrate":
            return super().act(action)
        c = self._cross
        if c is None:
            raise ValueError("nothing to calibrate on yet: step or play first")
        if float(self.spacing) <= 0: # type: ignore
            raise ValueError("calibrate needs the antenna spacing")
        off = np.degrees(measure.calibrate(c, float(self.spacing), float(self.cal_angle))) # type: ignore
        self.set("phase_offset", round(float(off), 2))

    def not_ready(self, why: str) -> Frame:
        return Frame([Axis(xmin=-settings.bearing.RANGE, xmax=settings.bearing.RANGE, xlabel="Angle off broadside (deg)")], title=self.TITLE, readout=[("Bearing", why)])

    def band(self, freqs: np.ndarray) -> np.ndarray:
        """The bins of the band asked for (all of them with none)"""
        if not str(self.freq).strip(): # type: ignore
            return np.ones(len(freqs), bool)
        c = hz(self.freq, 0.0) # type: ignore
        df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0
        w = hz(self.bw, 10 * df) # type: ignore
        return np.abs(freqs - c) <= w / 2

    def render(self):
        src = self.source
        if not src.paired:
            return self.not_ready("needs a second receiver: a second channel (the Radio controls, or --pair N) or a second radio (--device-b)")
        spacing = float(self.spacing) # type: ignore
        if spacing <= 0:
            return self.not_ready("set the antenna spacing (metres between the two antennas)")
        n = src.nfft
        a = src.spectra(SWEPT, "hanning", n)
        b = src.spectra(SWEPT, "hanning", n, second=True)
        k = min(len(a), len(b))
        if not k:
            return None
        fs = src.fs
        freqs = src.cf + (np.arange(n) - n // 2) * (fs / n)
        cross = measure.cross_spectrum(a[:k], b[:k], freqs)
        sel = measure.in_signal(cross, float(self.snr)) & self.band(freqs) # type: ignore
        if not sel.any():
            self._cross = None
            return self.not_ready(f"no bin stands {float(self.snr):g} dB over the floor" + (" in the band" if str(self.freq).strip() else "")) # type: ignore
        used = cross.select(sel)
        self._cross = used
        step = float(self.step) # type: ignore
        angles = np.arange(-settings.bearing.RANGE, settings.bearing.RANGE + step / 2, step)
        power = measure.pattern(used, spacing, angles, np.radians(float(self.phase_offset))) # type: ignore
        top = max(float(power.max()), 1e-300)
        db = 10 * np.log10(np.maximum(power / top, 1e-6))
        ang, width = measure.peak(angles, power)
        self.bearing = ang
        block = (src.epoch, src.seq)
        if block != self._block and int(self.history) > 0: # type: ignore
            self._rows.append(db)
        self._block = block
        high = float(np.max(np.abs(used.freqs)))
        axes = [Axis(
            xmin=-settings.bearing.RANGE, xmax=settings.bearing.RANGE, ymin=min(float(db.min()), settings.bearing.FLOOR) - 2, ymax=3.0, xlabel="Angle off broadside (deg)", ylabel="Power (dB of the peak)",
            traces=[Trace(db, angles, color=GREEN, name="bearing")],
            markers=[Marker(ang, 0.0, f"{ang:+.1f}°", YELLOW, kind="point")],
        )]
        if int(self.history) > 0 and self._rows: # type: ignore
            grid = np.asarray(self._rows)[::-1] # newest on top
            data = (np.clip((grid - settings.bearing.FLOOR) / -settings.bearing.FLOOR, 0.0, 1.0) * 255).astype(np.uint8)
            axes.append(Axis(xmin=-settings.bearing.RANGE, xmax=settings.bearing.RANGE, xlabel="Angle off broadside (deg)", ylabel="scans, newest on top", zmin=settings.bearing.FLOOR, zmax=0.0,
                             image=Image(data, cmap=self.cmap))) # type: ignore
        readout = [("Bearing", f"{ang:+.1f} deg from broadside" + (" (to the right of the first antenna)" if ang > 0 else "")),
                   ("Beam width", f"{width:.1f} deg (-3 dB)"),
                   ("Bins", f"{int(sel.sum())} of {n} between {fmt_hz(float(used.freqs.min()))} and {fmt_hz(float(used.freqs.max()))}"),
                   ("Coherence", f"{used.coherence():.2f}")]
        if measure.ambiguous(max(high, 1.0), spacing):
            readout.append(("Ambiguous", f"{spacing:g} m is {spacing * max(high, 1.0) / measure.C:.1f} wavelengths at {fmt_hz(high)}: more than one "
                                         "bearing fits the phase (half a wavelength or less has one)"))
        return Frame(axes, title=self.TITLE, readout=readout)
