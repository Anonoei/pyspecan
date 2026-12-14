"""The registry of marker kinds, what a kind is given (`Context`) and returns (`Result`), and the settings they share"""
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from ...measure import units
from ...measure.units import DENSITY_UNIT
from ...utils.registry import Registry
from ..frame import YELLOW, Band, Marker, Trace
from ..parse import freq_text
from ..settings import Setting

MARKER_KINDS: Registry = Registry("marker kind")

def marker_kind(name: str):
    def deco(cls):
        cls.NAME = name
        return MARKER_KINDS.register(name)(cls)
    return deco

COLUMNS = ["", "Type", "Freq", "Result"]
# actions of a marker that change the instrument, not the marker: the controller does them (center the analyzer on the
# marker, the plot's reference level at its level)
MARKER_TO = ("to center", "to ref")

@dataclass
class Context:
    """What a marker measures and what it may know about the plot it is on: the latest full resolution trace (dB in the
    plot's unit), the bin frequencies, the tuning, and two functions of the plot (`rbw`, `density_lin`). Not the plot:
    a marker kind needs nothing else, and the plot can change without them"""
    trace: np.ndarray
    freqs: np.ndarray
    fs: float
    cf: float
    unit: str
    rbw: Callable[[int], float]                       # the resolution bandwidth of an n point spectrum [Hz]
    density_lin: Callable[[np.ndarray], np.ndarray]   # a trace in `unit` -> linear power per Hz
    shown: np.ndarray | None = None                   # the trace as drawn (smoothed), where it differs
    source: object = None                             # the plot's Source, for kinds that analyse the samples
    globals: dict = field(default_factory=dict)       # the plot's global settings (dsp_freq...), read only
    found: dict = field(default_factory=dict)         # id -> (freq, level) of the markers evaluated so far
    widths: np.ndarray | None = None                  # each bin's width where the grid is not one spacing (a segmented sweep)
    _density: np.ndarray | None = None

    @property
    def n(self) -> int:
        return len(self.trace)

    @property
    def df(self) -> float:
        """The bin width (the typical one, where they differ)"""
        return self.fs / self.n if self.widths is None else float(np.median(self.widths))

    @property
    def edges(self) -> tuple[float, float]:
        if self.widths is None:
            return float(self.freqs[0] - self.df / 2), float(self.freqs[-1] + self.df / 2)
        return float(self.freqs[0] - self.widths[0] / 2), float(self.freqs[-1] + self.widths[-1] / 2)

    def freq_of(self, pos: float) -> float:
        """The frequency of a (fractional) bin position, as a peak interpolation gives it"""
        if self.widths is None:
            return float(self.freqs[0] + pos * self.df)
        return float(np.interp(pos, np.arange(self.n), self.freqs))

    def index_of(self, freq: float) -> int:
        """The bin nearest `freq`"""
        if self.widths is None:
            return int(np.clip(round((freq - self.freqs[0]) / self.df), 0, self.n - 1))
        i = int(np.searchsorted(self.freqs, freq))
        if i > 0 and (i == self.n or freq - self.freqs[i - 1] <= self.freqs[i] - freq):
            i -= 1
        return min(i, self.n - 1)

    def outside(self, lo: float, hi: float) -> bool:
        """The span [lo, hi] does not overlap the plot's frequency range at all (retuned away)"""
        e_lo, e_hi = self.edges
        return hi <= e_lo or lo >= e_hi

    def density(self) -> np.ndarray:
        """The trace as linear power per Hz, worked out once however many markers ask"""
        if self._density is None:
            self._density = self.density_lin(self.trace)
        return self._density

    def at(self, freq: float) -> tuple[float, float]:
        """(bin frequency, level) nearest `freq`"""
        i = self.index_of(freq)
        return float(self.freqs[i]), float(self.trace[i])

    def level_value(self, level: float, noise: bool = False) -> tuple[str, float, str]:
        """("level", the level, its unit) as level_text shows it, for Result.values"""
        if noise and not units.is_density(self.unit):
            return ("level", float(level - 10 * np.log10(self.rbw(self.n))), DENSITY_UNIT[self.unit])
        return ("level", float(level), self.unit)

    def level_text(self, level: float, noise: bool = False) -> str:
        """A level in the plot's unit, `noise` shows it per Hz (divided by the RBW)"""
        if noise and not units.is_density(self.unit):
            return f"{level - 10 * np.log10(self.rbw(self.n)):.2f} {DENSITY_UNIT[self.unit]}"
        return f"{level:.2f} {self.unit}"

@dataclass
class Result:
    rows: list[list[str]]                 # [freq, result] cells, the first row carries the marker's id
    marks: list[Marker] = field(default_factory=list)
    bands: list[Band] = field(default_factory=list)
    at: tuple[float, float] | None = None # (freq, level), what a delta can refer to
    values: list[tuple[str, float, str]] = field(default_factory=list) # (name, number, unit): what a trend plots
    traces: list[Trace] = field(default_factory=list)  # lines to draw (a limit line)
    verdict: tuple[str, float, float] | None = None    # ("PASS" / "FAIL", margin dB, freq of the worst point): a limit's log

class MarkerKind:
    NAME = ""
    PARAMS: tuple[Setting, ...] = ()
    COLOR = YELLOW
    ACTIONS: tuple[str, ...] = () # what `act` does, views offer them as buttons

    def evaluate(self, ctx: Context, mid: str, p: dict) -> Result:
        raise NotImplementedError()

    def act(self, ctx: Context, mid: str, p: dict, action: str) -> None:
        """Change the params `p` by an action (a peak marker's next peak) on the plot's latest trace"""
        raise ValueError(f"{self.NAME} has no action {action!r}")

SETTING_NOISE = Setting("noise", "Per Hz", "check", default=False, help="show the level per Hz (divided by the RBW)")
SETTING_FREQ = Setting("freq", "Freq", "text", default="", coerce=freq_text, hint="center", help="frequency, like 1.2M")
SETTING_BW = Setting("bw", "Bandwidth", "text", default="", coerce=freq_text, hint="span / 10", help="bandwidth, like 200k")
