"""Declarative plot settings

A plot declares what the user can change once, as `Setting`s. Defaults,
parsing and validation live here, and every view builds its widgets from the
same descriptors (html inputs, tk widgets, console commands).
"""
import importlib.util
from dataclasses import dataclass, replace
from typing import Any, Callable

from .._env import get as env_get
from . import colormap
from .frame import CAMERAS
from .parse import antenna_text, baud_text, freq_text, quantity

KINDS = ("number", "int", "text", "select", "check")
SCOPES = ("plot", "link", "global") # where a value lives: in the plot, shared by its link group, shared by every plot

@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    kind: str = "number"
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    options: tuple = ()
    hint: str = ""
    reset: bool = False            # changing it clears the plot's accumulated state
    coerce: Callable | None = None # custom parser for kind "text"
    flags: tuple = ()              # command line flags, exposes the setting as an argument
    help: str = ""
    group: str = "General"         # section views show it in
    scope: str = "plot"            # see SCOPES
    advanced: bool = False         # folded away under the section's "Expert"
    when: tuple = ()               # (key, value, ...): shown only while the plot's setting `key` is one of the values
    auto: Any = None               # a text setting that also takes "auto": the number it then stands for (None: it does not mean a number)
    unit: str = ""                 # "hz" or "time": a quantity written with a unit (100M, 2m), views help type and step it
    saved: bool = True             # False: not part of a saved setup (a layout, preset or register), turned on by hand each time
    hidden: bool = False           # no widget: a view changes it by what is done to the plot (a zoom window)

    def __post_init__(self):
        if not self.unit and self.coerce is not None: # said by the parser it uses
            object.__setattr__(self, "unit", getattr(self.coerce, "unit", ""))
        if self.kind not in KINDS:
            raise ValueError(f"unknown setting kind {self.kind!r}")
        if self.scope not in SCOPES:
            raise ValueError(f"unknown setting scope {self.scope!r}")

    def with_(self, **changes) -> "Setting":
        return replace(self, **changes)

    def parse(self, value):
        """Validate `value` and return it as the setting's python type, raises ValueError"""
        if self.kind == "check":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if self.kind == "select":
            if value not in self.options:
                raise ValueError(f"{self.label}: {value!r} is not one of {', '.join(map(str, self.options))}")
            return value
        if self.kind == "text":
            return self.coerce(value) if self.coerce else str(value)
        try:
            value = int(float(value)) if self.kind == "int" else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{self.label}: {value!r} is not a number") from None
        if self.min is not None and value < self.min:
            raise ValueError(f"{self.label} must be at least {self.min:g}")
        if self.max is not None and value > self.max:
            raise ValueError(f"{self.label} must be at most {self.max:g}")
        return value

    def to_dict(self) -> dict:
        """json-serializable description for views"""
        d = {"key": self.key, "label": self.label, "kind": "number" if self.kind == "int" else self.kind,
             "group": self.group, "scope": self.scope, "advanced": self.advanced}
        if self.kind == "int":
            d["step"] = 1
        for k in ("min", "max", "step", "hint", "help"):
            v = getattr(self, k)
            if v not in (None, ""):
                d[k] = v
        if self.unit:
            d["unit"] = self.unit
        if self.when:
            d["when"] = list(self.when)
        if self.kind == "text" and (self.default == "auto" or self.auto is not None):
            d["auto"] = True # a value or "auto": a view offers an Auto / Manual switch
        if self.kind == "select":
            d["options"] = list(self.options)
        return d

def override(settings: tuple, **changes) -> tuple:
    """Copy of `settings` with per-key changes: override(S, vbw={"default": 0.0})"""
    out = []
    for s in settings:
        out.append(s.with_(**changes[s.key]) if s.key in changes else s)
    return tuple(out)

def without(settings: tuple, *keys) -> tuple:
    return tuple(s for s in settings if s.key not in keys)

def by_key(settings, key: str) -> Setting | None:
    return next((s for s in settings if s.key == key), None)

def _have_rpps() -> bool:
    """Is the optional DSP library (rpps) installed. Found without importing it, the plots that use it import it
    when they first run. PYSPECAN_NO_RPPS=1 hides it"""
    if env_get("PYSPECAN_NO_RPPS"):
        return False
    try:
        return importlib.util.find_spec("rpps") is not None
    except (ImportError, ValueError):
        return False

HAVE_RPPS = _have_rpps()

_TIME_PREFIX = {"n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}

def parse_time(value) -> float:
    """'10u', '2.5ms', '1e-3', '' -> seconds, 0 for blank or 'auto'"""
    s = str(value).strip().lower().removesuffix("s").strip()
    if s in ("", "auto", "0"):
        return 0.0
    mul = 1.0
    if s[-1] in _TIME_PREFIX:
        s, mul = s[:-1], _TIME_PREFIX[s[-1]]
    try:
        v = float(s) * mul
    except ValueError:
        raise ValueError(f"{value!r} is not a time, use e.g. 10u, 2m, 0.5") from None
    if v < 0:
        raise ValueError("time must not be negative")
    return v

def age_text(value) -> str:
    """coerce for the time cursor: how long ago, in seconds ('' for the newest). A drag on a plot whose time runs back from now (negative)
    gives its distance from now"""
    s = str(value).strip()
    if s.startswith("-"):
        s = s[1:]
    parse_time(s)
    return s

@quantity("time")
def time_text(value) -> str:
    """coerce for text settings holding a time, blank and 'auto' stay as given"""
    parse_time(value)
    return str(value).strip()

# the colors of an image
# where a 3d plot is looked at from (`plots.frame.CAMERAS`); a drag turns the view away, choosing a camera turns it back
SETTING_CAMERA = Setting("camera", "Camera", "select", default="default", options=tuple(CAMERAS), group="Display",
                         help="where the 3d plot is looked at from: default, waterfall (the classic), front (levels across, time away), "
                              "side (time across, levels up), top (a spectrogram seen from above), isometric; drag to turn it from there")
SETTING_CMAP = Setting("cmap", "Colors", "select", default="magma", options=tuple(colormap.names()), help="image color map", group="Display")

# a moment in the past that every plot with a time axis marks and reads, dragged on any of them
SETTING_CURSOR = Setting("time_cursor", "Time cursor", "text", default="", coerce=age_text, hint="newest", flags=("--time_cursor",), scope="global", group="Cursor",
                         help="how long ago [s]: the Spectrogram Slices cut it, Peak Track and Floor Trend mark it and read what they had then; drag the line on any of them")

# the signal the DSP plots analyse (pyspecan.plots.dsp), shared by every plot: picking a signal's box on any
# spectrum selects it for all of them
ANALYSIS_SETTINGS = (
    Setting("dsp_freq", "Signal freq", "text", default="", coerce=freq_text, hint="strongest", flags=("--dsp_freq",),
            scope="global", group="Analysis", help="center of the signal the DSP plots analyse, blank for the strongest found"),
    Setting("dsp_bw", "Signal BW", "text", default="", coerce=freq_text, hint="as found", flags=("--dsp_bw",),
            scope="global", group="Analysis", help="its bandwidth, blank for the width the signal search found"),
    Setting("dsp_mod", "Modulation", "select", default="auto", options=("auto", "bpsk", "qpsk", "8psk", "16QAM", "64QAM"),
            flags=("--dsp_mod",), scope="global", group="Analysis", help="the constellation to lock to, 'auto' finds it"),
    Setting("dsp_baud", "Symbol rate", "text", default="", coerce=baud_text, hint="auto", flags=("--dsp_baud",),
            scope="global", group="Analysis", help="symbol rate when known, like 50k, blank to find it"),
)

# instrument wide, every plot reads the same values
GLOBAL_SETTINGS = (
    Setting("cal_db", "Cal (dBm @ 0 dBFS)", "number", default=0.0, step=1, reset=True, flags=("--cal_db",), scope="global", group="Calibration",
            help="dBm reading of a full scale tone, for the dBm units"),
    Setting("cal_source", "Cal source", "select", default="auto", options=("auto", "manual"), reset=True, flags=("--cal_source",),
            scope="global", group="Calibration", advanced=True,
            help="auto: the radio's own level calibration (pysdrlib) when it has one, else Cal; manual: always Cal"),
    Setting("ext_gain", "Ext gain (dB)", "number", default=0.0, step=1, reset=True, flags=("--ext_gain",), scope="global", group="Calibration", advanced=True,
            help="gain ahead of the receiver, removed from dBm readings"),
    Setting("transducer", "Transducer", "text", default="", coerce=antenna_text, hint="CSV file", flags=("--transducer",), scope="global",
            group="Calibration", advanced=True, help="a CSV of 'frequency, dB' points added to every calibrated level (dBm, dBmV, dBuV, dBuV/m): a cable's "
            "loss as a positive number, a preamp's gain as a negative one; interpolated, held at its ends"),
    Setting("antenna", "Antenna factor", "text", default="", coerce=antenna_text, hint="CSV file", flags=("--antenna",), scope="global",
            group="Calibration", advanced=True, help="a CSV of 'frequency, dB' points (an antenna factor in dB/m) that the dBuV/m unit adds to dBuV, "
            "interpolated between points"),
    SETTING_CURSOR,
    Setting("flat_corr", "Flatness correction", "check", default=True, flags=("--flat_corr",), scope="global", group="Calibration", advanced=True,
            help="take the receiver's response across its band (stored with a PSD's 'store flat') out of the spectrum plots, so "
            "the edges do not roll off"),
) + (ANALYSIS_SETTINGS if HAVE_RPPS else ())
