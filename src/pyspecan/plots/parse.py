"""Setting values as text and back: frequencies ("1.2M"), lists of them, optional numbers, and a frequency for people to read"""
from ..obj import Frequency


def fmt_hz(v: float) -> str:
    """1234567 -> '1.235 MHz'"""
    a = abs(v)
    for scale, name in ((1e9, "GHz"), (1e6, "MHz"), (1e3, "kHz")):
        if a >= scale:
            return f"{v/scale:.4g} {name}"
    return f"{v:.4g} Hz"

def freq_text(value) -> str:
    """coerce for text settings holding a frequency like '1.2M', blank stays blank"""
    s = str(value).strip()
    if s:
        Frequency.get(s)
    return s

def freq_list_text(value) -> str:
    """coerce for text settings holding a comma separated list of frequencies"""
    parts = [p.strip() for p in str(value).split(",") if p.strip()]
    for p in parts:
        Frequency.get(p)
    return ", ".join(parts)

def hz(value: str, default: float) -> float:
    """A freq_text setting as Hz, `default` when blank"""
    return Frequency.get(value).raw if str(value).strip() else float(default)

def hz_list(value: str) -> list[float]:
    return [Frequency.get(p).raw for p in str(value).split(",") if p.strip()]

def optional_float(value) -> str:
    s = str(value).strip()
    if s:
        float(s)
    return s

def ref_level(value):
    if str(value).strip().lower() in ("", "auto"):
        return "auto"
    return float(value)
