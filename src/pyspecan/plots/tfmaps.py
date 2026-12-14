"""More ways to look at a spectrogram: slices through it, its change, a decaying maximum and the occupancy of each bin

All four keep the rows of an RT Spectrogram (one per block, the mean of the block's overlapped frames) and differ in what is
made of them: `Spectrogram Slices` adds the spectrum at one time and the level at one frequency; `Delta Spectrogram` shows each
row against the one before it (or a stored one); `Decay Spectrogram` shows each bin's maximum fading at a rate, so a burst that
has gone still leaves its mark; `Occupancy Map` shows the share of the block's frames in which each bin was above a threshold.
"""
import numpy as np

from ..measure.dual import mean_db
from ..measure.peaks import floor_of
from .base import About, plot
from .frame import GREEN, IMAGE, LINE, Axis, Marker, Trace, fmt_time
from .parse import fmt_hz, freq_text, hz
from .settings import Setting, parse_time
from .source import RT
from .spg import RTSPG, LevelRange, _Spectrogram


def _defaults(settings, **values):
    """`settings` with the defaults of some changed"""
    return tuple(s.with_(default=values[s.key]) if s.key in values else s for s in settings)


class _Cached:
    """The row a block makes, worked out once however often it is drawn (a setting or a marker redraws the same block)"""
    def reset(self):
        super().reset() # type: ignore
        self._ckey = None # a row worked out with other settings is not this one

    def block_key(self):
        return (self.source.epoch, self.source.seq) # type: ignore

    def cached(self, make):
        key = self.block_key()
        if getattr(self, "_ckey", None) != key:
            self._cval, self._ckey = make(), key
        return self._cval

    def mean_row(self) -> np.ndarray | None:
        rows = self.psd_rows(RT, smooth=False) # type: ignore
        return mean_db(rows) if len(rows) else None


@plot("Spectrogram Slices")
class SpectrogramSlices(RTSPG):
    """An RT Spectrogram with two cuts through it: the spectrum at one time (the `Time cursor`, back from the newest row, shared with the other plots that have one) and the level
    at one frequency (`Cut frequency`, blank for the strongest bin of the newest row) against time. The cuts are what to read levels
    from, the image is where to look"""
    TITLE = "Spectrogram Slices"
    FEATURES = frozenset({IMAGE, LINE})
    ABOUT = About(
        data="An RT Spectrogram's rows, and from them the row at the cut time and the column at the cut frequency",
        shows="The spectrogram, the spectrum at the cut time (middle) and the level at the cut frequency against time (below), with "
              "the cuts marked",
        use=("Read a burst's level and length off a spectrogram", "See how one frequency changes over time beside the whole band",
             "Compare the spectrum now and a moment ago"),
        cost=0.6,
    )
    SETTINGS = RTSPG.SETTINGS + (
        Setting("cut_freq", "Cut frequency", "text", default="", coerce=freq_text, hint="strongest", group="Cuts",
                help="the frequency of the level-against-time cut; blank takes the strongest bin of the newest row"),
    )

    def render(self):
        frame = super().render()
        if frame is None or not self._rows:
            return frame
        rows = np.asarray(self._rows, dtype=np.float32) # oldest first
        n, bins = rows.shape # type: ignore
        dt = self._dt or 0.0
        f = np.asarray(self.bin_freqs(bins))
        k = int(np.argmin(np.abs(f - hz(self.cut_freq, 0.0)))) if self.cut_freq else int(np.argmax(rows[-1])) # type: ignore
        age = min(n - 1, max(0, int(round(parse_time(self.time_cursor) / dt)) if dt > 0 else 0)) # type: ignore
        cut = rows[n - 1 - age]
        level = rows[::-1, k] # newest first: age ascending
        ages = np.arange(n) * dt
        span = (float(ages[-1]) if n > 1 and dt > 0 else 1.0)
        image = frame.axes[0]
        image.markers.append(Marker(float(f[k]), 0.0, label=fmt_hz(f[k]), kind="vline", color=GREEN, edit="cut_freq"))
        lo, hi = float(min(cut.min(), level.min())), float(max(cut.max(), level.max()))
        pad = max(1.0, 0.05 * (hi - lo))
        frame.axes += [
            Axis(xmin=float(f[0]), xmax=float(f[-1]), ymin=lo - pad, ymax=hi + pad, xfmt="freq", ylabel="Level (dB)",
                 traces=[Trace(cut, f, name="slice")], markers=[Marker(float(f[k]), 0.0, kind="vline", color=GREEN, edit="cut_freq")]),
            Axis(xmin=0.0, xmax=span, ymin=lo - pad, ymax=hi + pad, xfmt="time", xlabel="Time ago", ylabel="Level (dB)",
                 traces=[Trace(level, ages, color=GREEN, name="column")], markers=[Marker(age * dt, 0.0, kind="vline", edit="time_cursor")]),
        ]
        frame.readout += [("Cut", f"{fmt_hz(f[k])} at {fmt_time(age * dt)} ago: {float(rows[n - 1 - age, k]):.1f} dB"),
                          ("Column", f"{float(level.min()):.1f} to {float(level.max()):.1f} dB over {fmt_time(span)}")]
        return frame


@plot("Delta Spectrogram")
class DeltaSpectrogram(_Cached, _Spectrogram):
    """Each row less the one before it (`previous`) or less a stored row (`reference`: store it with the action), in dB: what
    changed, as color on a symmetric scale, where the plain spectrogram shows what is. A signal that appears is bright, one that
    goes is dark, a steady one is neutral"""
    TITLE = "Delta Spectrogram"
    CATEGORY = "Time-frequency"
    ACTIONS = LevelRange.ACTIONS + ("store reference",)
    ABOUT = About(
        data="An RT Spectrogram's rows, each less the previous row or a stored reference row",
        shows="Frequency across, time downward, the change in dB as color (positive up, negative down, zero in the middle)",
        use=("See what appeared or went away between blocks", "Compare a band against a stored quiet reference to find new signals",
             "Spot slow drift that the level colors hide"),
        cost=0.6,
    )
    SETTINGS = _defaults(_Spectrogram.SETTINGS, color_min="-10", color_max="10") + (
        Setting("against", "Against", "select", default="previous", options=("previous", "reference"), group="Level",
                help="previous: each row less the row before; reference: less the row stored with the 'store reference' action"),
    )

    def reset(self):
        super().reset()
        self._prev = None
        self._ref = None
        self._now = None

    def changed(self, key):
        super().changed(key)
        if key == "against": # the rows are of the other comparison: start them over, the stored reference stays
            self._rows.clear()
            self._hist.refill([])
            self._clear, self._ckey, self._prev = True, None, None

    def act(self, action):
        if action == "store reference":
            if self._now is None:
                raise ValueError("nothing to store yet: step or play first")
            self._ref = self._now.copy()
        else:
            super().act(action)

    def raw_rows(self):
        def make():
            row = self.mean_row()
            if row is None:
                return np.empty((0, 0), np.float32)
            self._now = row
            if self.against == "reference": # type: ignore
                base = self._ref if self._ref is not None and len(self._ref) == len(row) else row
            else:
                base = self._prev if self._prev is not None and len(self._prev) == len(row) else row
            self._prev = row
            return (row - base)[None]
        return self.cached(make)

    def render(self):
        frame = super().render()
        if frame is not None and self.against == "reference" and self._ref is None: # type: ignore
            frame.readout.append(("Reference", "none stored: use 'store reference' (the change shown is zero)"))
        return frame


@plot("Decay Spectrogram")
class DecaySpectrogram(_Cached, _Spectrogram):
    """A spectrogram of each bin's maximum fading at `Decay` dB per second: a burst that has gone still leaves its mark, fading, and
    a steady signal is as strong as it is. Each row is the held maximum, so the picture is a waterfall of persistence"""
    TITLE = "Decay Spectrogram"
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data="An RT Spectrogram's rows, each held at the larger of the new level and the held one less the decay over the block's time",
        shows="Frequency across, time downward, the decaying maximum as color",
        use=("Catch intermittent signals that a plain spectrogram's rows lose between looks", "See how recently a frequency was in use"),
        cost=0.6,
    )
    SETTINGS = _Spectrogram.SETTINGS + (
        Setting("decay", "Decay", "number", default=20.0, min=0.0, max=1000.0, step=5, reset=True, group="Level",
                help="dB per second a held level falls: 0 holds every maximum"),
    )

    def reset(self):
        super().reset()
        self._held = None

    def raw_rows(self):
        def make():
            row = self.mean_row()
            if row is None:
                return np.empty((0, 0), np.float32)
            fall = float(self.decay) * self.stream_step() # type: ignore
            held = self._held
            self._held = row if held is None or len(held) != len(row) else np.maximum(row, held - fall)
            return self._held[None].copy()
        return self.cached(make)


@plot("Occupancy Map")
class OccupancyMap(_Cached, _Spectrogram):
    """The share of each block's frames in which each bin was over a threshold, against time: where, when and how often a band
    is used. The threshold is a level (`Threshold`), or `auto`: the median of the block's levels plus `Margin`, so it follows the
    noise floor"""
    TITLE = "Occupancy Map"
    _level = 0.0 # the threshold of the newest row
    CATEGORY = "Time-frequency"
    ABOUT = About(
        data="Each block's overlapped frames compared with the threshold bin by bin: the share of frames over it, one row a block (the Occupancy plot counts since the last reset instead)",
        shows="Frequency across, time downward, the share of the block's frames over the threshold as color (0 to 1)",
        use=("Survey who uses a band and when", "Find channels that are busy only some of the time", "Set a threshold to the floor and watch what crosses it"),
        cost=1.4,
    )
    SETTINGS = _defaults(_Spectrogram.SETTINGS, color_min="0", color_max="1") + (
        Setting("threshold", "Threshold", "text", default="auto", coerce=lambda v: str(v).strip() if str(v).strip() in ("", "auto") else str(float(v)),
                hint="auto, level", group="Level", help="the level a bin is occupied over; 'auto': the median of the block's levels plus the margin"),
        Setting("margin", "Margin", "number", default=6.0, min=0.0, max=60.0, step=1, group="Level",
                help="dB over the block's median level that 'auto' puts the threshold at"),
    )

    def smooth(self, psd):
        return psd # a share of frames is not a level: the VBW would blur a narrow signal's 1 over its neighbours

    def level_range(self, values):
        return float(0 if self.color_min == "auto" else self.color_min), float(1 if self.color_max == "auto" else self.color_max) # type: ignore

    def raw_rows(self):
        def make():
            frames = self.psd_rows(RT, smooth=False)
            if not len(frames):
                return np.empty((0, 0), np.float32)
            auto = self.threshold in ("", "auto") # type: ignore
            level = floor_of(frames) + float(self.margin) if auto else float(self.threshold) # type: ignore
            self._level = level
            return (frames > level).mean(axis=0, dtype=np.float32)[None]
        return self.cached(make)

    def render(self):
        frame = super().render()
        if frame is not None and getattr(self, "_rows", None):
            frame.readout.append(("Threshold", f"{self._level:.1f} dB" + (" (the block's median and the margin)" if self.threshold in ("", "auto") else ""))) # type: ignore
            frame.readout.append(("Occupied", f"{float(np.mean(self._rows[-1])) * 100:.1f}% of the bins in the newest row")) # type: ignore
        return frame
