"""What a setting was asked for against what it got: a power of two FFT cannot give any RBW, a radio snaps a rate to one it has.
The server keeps the note (`Plot.notes()`, a radio control's `note`, `Controller.get_state()["notes"]`) and every view shows it
beside the setting"""
import math
from collections.abc import Callable


def asked_note(asked, got, fmt: Callable[[float], str] = str, tol: float = 0.02) -> str | None:
    """`asked 3 kHz, got 3.05 kHz` when the two numbers differ by more than `tol` (a fraction of what was asked), else None"""
    try:
        a, g = float(asked), float(got)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(a) and math.isfinite(g)) or a == 0 or abs(g - a) <= tol * abs(a):
        return None
    return f"asked {fmt(a)}, got {fmt(g)}"
