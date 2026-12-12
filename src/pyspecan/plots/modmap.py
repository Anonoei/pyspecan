"""Modulation Map: the spectrum of every frequency's level over time, frequency against modulation rate"""
import numpy as np

from ..measure import units
from .base import About, plot
from .frame import IMAGE, Axis, Frame, Image
from .freq import FreqPlot
from .parse import fmt_hz
from .settings import SETTING_CMAP, Setting
from .source import RT


@plot("Modulation Map")
class ModulationMap(FreqPlot):
    """A spectrogram transformed along time: for each frequency bin, the spectrum of its power over the block's overlapped
    frames. The x axis is the frequency of the signal, the y axis the **rate** its level varies at. A steady carrier is
    nothing, a pulsed or amplitude-modulated one is a spot at its rate (and at the harmonics of it), a hopper or a bursty
    channel smears across rates. The most it shows is half the frame rate (`Overlap` and the FFT size set it)"""
    TITLE = "Modulation Map"
    MARKERS = False # not a level against frequency: what markers measure
    CATEGORY = "Time-frequency"
    FEATURES = frozenset({IMAGE})
    ABOUT = About(
        data="Each block's overlapped frames' power, transformed along time for every bin: its depth of modulation against rate",
        shows="Frequency across, modulation rate up, how far each rate stands over the bin's own variation (dB) as color; the readout gives the strongest one's depth",
        use=("Find the pulse or modulation rate of every signal in a band at once", "Tell a steady carrier from a pulsed one",
             "Separate signals on one frequency by how they are keyed"),
        cost=2.3,
    )
    SETTINGS = FreqPlot.SETTINGS + (
        Setting("dyn_range", "Range (dB)", "number", default=30.0, min=6.0, max=100.0, step=5, group="Display", help="levels shown below the strongest"),
        SETTING_CMAP,
    )

    def render(self):
        rows = self.psd_rows(RT, smooth=False)
        k = len(rows)
        if k < 8:
            return None
        n = rows.shape[-1]
        lin = units.db_to_lin(rows.astype(np.float64))
        mean = lin.mean(axis=0)
        win = np.hanning(k)[:, None]
        e = np.fft.rfft((lin - mean) * win, axis=0)[1:] # no row for rate 0
        depth = 2 * np.abs(e) / win.sum() / np.maximum(mean, 1e-30) # of the bin's mean power: what the signal's modulation is
        # a bin of noise varies as much as it is strong (a depth of 100 % or more), so a rate counts by how far it stands over what a
        # bin's own variation would give at any rate: that, in dB, is the picture; the depth is in the readout
        noise = np.maximum(lin.std(axis=0), 1e-30) * np.sqrt(np.sum(win ** 2))
        db = 20 * np.log10(np.maximum(np.abs(e) / noise, 1e-6))
        frame_rate = self.source.fs / self.source.hop(RT, self.plot_nfft())
        top = float(db.max())
        rng = float(self.dyn_range) # type: ignore
        img = (np.clip((db - (top - rng)) / rng, 0.0, 1.0) * 255).astype(np.uint8)[::-1] # row 0: the fastest rate
        fmin, fmax = self.source.freq_range()
        peak = np.unravel_index(int(np.argmax(db)), db.shape)
        rate = (peak[0] + 1) * frame_rate / k
        return Frame([Axis(xmin=fmin, xmax=fmax, xfmt="freq", ymin=frame_rate / k, ymax=frame_rate / 2, yfmt="freq",
                           xlabel="Frequency", ylabel="Modulation rate", image=Image(img, cmap=self.cmap))], # type: ignore
                     title=self.TITLE, readout=[
            ("Frames", f"{k} at {fmt_hz(frame_rate)}"), ("Rates", f"{fmt_hz(frame_rate / k)} to {fmt_hz(frame_rate / 2)}"),
            ("Strongest", f"{fmt_hz(float(fmin + (peak[1] + 0.5) * (fmax - fmin) / n))} varies at {fmt_hz(float(rate))}, {float(db[peak]):.0f} dB over the bin's own variation (depth {float(depth[peak]) * 100:.0f}% of its power)")])
