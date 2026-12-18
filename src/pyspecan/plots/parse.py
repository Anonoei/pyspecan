"""Setting values as text and back: frequencies ("1.2M"), lists of them, optional numbers, and a frequency for people to read"""
import pathlib

from pysdrlib import units


def quantity(unit: str):
    """Mark a setting parser as reading a quantity written with a unit: "hz" or "time" (a Setting that uses it says so, and views help
    type and step it)"""
    def mark(fn):
        fn.unit = unit
        return fn
    return mark

def fmt_hz(v: float) -> str:
    """1234567 -> '1.235 MHz' (four significant digits)"""
    return units.format(float(f"{v:.4g}"), "Hz")

@quantity("hz")
def freq_text(value) -> str:
    """coerce for text settings holding a frequency like '1.2M', blank stays blank"""
    s = str(value).strip()
    if s:
        units.parse_hz(s)
    return s

_root: pathlib.Path | None = None # the web view's --root
_trusted: set[str] = set()        # tables named before it was set: the command line's and its layout's

def restrict(root: pathlib.Path | None):
    """From now on a correction table is only read from under `root` (None: from anywhere); those read so far stay allowed"""
    global _root
    _root = root

def _load_table(name: str):
    from ..measure import correction
    path = pathlib.Path(name).expanduser().resolve()
    if _root is None:
        _trusted.add(str(path))
    elif _root not in path.parents and str(path) not in _trusted:
        raise ValueError("path is outside the allowed root")
    correction.load(name)

def antenna_text(value) -> str:
    """coerce for the text setting naming a correction table's CSV file: blank for none, else a file that reads"""
    s = str(value).strip()
    if s:
        _load_table(s)
    return s

def enr_text(value) -> str:
    """coerce for the noise source's ENR: a number of dB, or a CSV file of 'frequency, dB' points that reads"""
    s = str(value).strip()
    if not s:
        raise ValueError("the ENR is a number of dB or a CSV file")
    try:
        return f"{float(s):g}"
    except ValueError:
        _load_table(s)
    return s

def freq_list_text(value) -> str:
    """coerce for text settings holding a comma separated list of frequencies"""
    parts = [p.strip() for p in str(value).split(",") if p.strip()]
    for p in parts:
        units.parse_hz(p)
    return ", ".join(parts)

@quantity("hz")
def rbw_text(value) -> str:
    """coerce for the RBW setting: "auto" (blank too), or a resolution bandwidth like 3k"""
    s = str(value).strip()
    if not s or s.lower() == "auto":
        return "auto"
    if units.parse_hz(s) <= 0:
        raise ValueError(f"an RBW is above 0 Hz, not {s!r}")
    return s

def vbw_value(value) -> float | str:
    """coerce for the VBW setting: a bare number is bins of the plot's own spectrum (0: off), with a unit (3k, 500 Hz) it
    is a bandwidth, kept as text and made into bins for each plot's FFT size"""
    if str(value).strip().lower() == "auto":
        return "auto" # what the plot's own setting says it stands for
    if isinstance(value, bool):
        raise ValueError(f"a VBW is a number of bins or a bandwidth like 3k, not {value!r}")
    if isinstance(value, (int, float)):
        out = float(value)
    else:
        s = str(value).strip()
        try:
            out = float(s)
        except ValueError:
            try:
                out = units.parse_hz(s)
            except Exception:
                raise ValueError(f"a VBW is a number of bins or a bandwidth like 3k, not {s!r}") from None
            if out < 0:
                raise ValueError(f"a VBW is not negative, not {s!r}")
            return s
    if not out >= 0 or out == float("inf"):
        raise ValueError(f"a VBW is not negative, not {value!r}")
    return out

def hz(value: str, default: float) -> float:
    """A freq_text setting as Hz, `default` when blank"""
    return units.parse_hz(value) if str(value).strip() else float(default)

def hz_list(value: str) -> list[float]:
    return [units.parse_hz(p) for p in str(value).split(",") if p.strip()]

def limit_points(value) -> list[tuple[float, float]]:
    """A limit line as 'freq:level' pairs, '1M:-40, 2M:-50, 3M:-50': [(Hz, level)] in rising frequency (the same
    frequency twice makes a step)"""
    out = []
    for part in str(value).split(","):
        if not part.strip():
            continue
        f, sep, level = part.partition(":")
        if not sep:
            raise ValueError(f"a limit point is freq:level, like 1M:-40, not {part.strip()!r}")
        try:
            out.append((units.parse_hz(f.strip()), float(level)))
        except ValueError:
            raise ValueError(f"a limit point is freq:level, like 1M:-40, not {part.strip()!r}") from None
    if any(b[0] < a[0] for a, b in zip(out, out[1:])):
        raise ValueError("limit points go in rising frequency")
    if len(out) == 1:
        raise ValueError("a limit line needs at least two points")
    return out

def mask_segments(value) -> list[tuple[float, float, float]]:
    """An emission mask as 'start:stop:level' segments, '0:1M:-30, 1M:5M:-45': [(start Hz, stop Hz, level)], offsets from
    the channel's edge, rising and not overlapping"""
    out = []
    for part in str(value).split(","):
        if not part.strip():
            continue
        bits = part.split(":")
        try:
            if len(bits) != 3:
                raise ValueError
            a, b, level = units.parse_hz(bits[0].strip()), units.parse_hz(bits[1].strip()), float(bits[2])
        except ValueError:
            raise ValueError(f"a mask segment is start:stop:level, like 0:1M:-30, not {part.strip()!r}") from None
        if not 0 <= a < b:
            raise ValueError(f"a mask segment runs from a smaller offset to a larger one, not {part.strip()!r}")
        if out and a < out[-1][1]:
            raise ValueError(f"mask segments go in rising offsets and do not overlap, at {part.strip()!r}")
        out.append((a, b, level))
    return out

def mask_text(value) -> str:
    """coerce for the text setting holding an emission mask, blank stays blank"""
    s = str(value).strip()
    mask_segments(s)
    return s

def limit_text(value) -> str:
    """coerce for the text setting holding a limit line, blank stays blank"""
    s = str(value).strip()
    limit_points(s)
    return s

parse_baud = units.Quantity("a symbol rate such as 50k", unit="Bd", minimum=0)

def baud_text(value) -> str:
    """coerce for text settings holding a symbol rate like '50k', blank stays blank"""
    s = str(value).strip()
    if s:
        parse_baud(s)
    return s

def optional_float(value) -> str:
    s = str(value).strip()
    if s:
        float(s)
    return s

def ref_level(value):
    if str(value).strip().lower() in ("", "auto"):
        return "auto"
    return float(value)
