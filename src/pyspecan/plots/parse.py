"""Setting values as text and back: frequencies ("1.2M"), lists of them, optional numbers, and a frequency for people to read"""
from pysdrlib import units


def fmt_hz(v: float) -> str:
    """1234567 -> '1.235 MHz' (four significant digits)"""
    return units.format(float(f"{v:.4g}"), "Hz")

def freq_text(value) -> str:
    """coerce for text settings holding a frequency like '1.2M', blank stays blank"""
    s = str(value).strip()
    if s:
        units.parse_hz(s)
    return s

def freq_list_text(value) -> str:
    """coerce for text settings holding a comma separated list of frequencies"""
    parts = [p.strip() for p in str(value).split(",") if p.strip()]
    for p in parts:
        units.parse_hz(p)
    return ", ".join(parts)

def hz(value: str, default: float) -> float:
    """A freq_text setting as Hz, `default` when blank"""
    return units.parse_hz(value) if str(value).strip() else float(default)

def hz_list(value: str) -> list[float]:
    return [units.parse_hz(p) for p in str(value).split(",") if p.strip()]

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
