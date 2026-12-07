"""Emission limit lines of the common EMC standards, as (frequency Hz, level) points: reference values for pre-compliance

Each is a stepped or sloped line a spectrum is held under: the same frequency twice is a step, and a slope that falls with
the logarithm of frequency (CISPR's conducted limits) is given as enough points to follow it. The levels are the standards'
for the class, port and measurement distance named, on the detector named; check the current edition before relying on one
for more than a pre-compliance look, and remember a measurement here is not a calibrated receiver's.
"""
import numpy as np


def _log_slope(f0: float, l0: float, f1: float, l1: float, points: int = 8) -> list[tuple[float, float]]:
    """A line from (f0, l0) to (f1, l1) that is straight against log10 of frequency, as `points` points"""
    f = np.geomspace(f0, f1, points)
    return [(float(a), float(l0 + (l1 - l0) * np.log10(a / f0) / np.log10(f1 / f0))) for a in f]

def _steps(*segments: tuple[float, float, float]) -> list[tuple[float, float]]:
    """(start, stop, level) flat segments, each starting where the last stopped, as the points of a stepped line"""
    out: list[tuple[float, float]] = []
    for lo, hi, level in segments:
        out += [(lo, level), (hi, level)]
    return out

def _conducted(a: float, b: float, c: float, d: float, e: float) -> list[tuple[float, float]]:
    """150 kHz to 30 MHz: `a` to `b` dBuV sloping over 150 to 500 kHz, `c` over 0.5 to 5 MHz, `d` over 5 to 30 MHz (e unused)"""
    return _log_slope(150e3, a, 500e3, b) + [(500e3, c), (5e6, c), (5e6, d), (30e6, d)]

M = 1e6
LIMITS: dict[str, dict] = {
    "CISPR 32 B radiated 10 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                                 "points": _steps((30 * M, 230 * M, 30.0), (230 * M, 1000 * M, 37.0))},
    "CISPR 32 A radiated 10 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                                 "points": _steps((30 * M, 230 * M, 40.0), (230 * M, 1000 * M, 47.0))},
    "CISPR 32 B radiated 3 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                                "points": _steps((30 * M, 230 * M, 40.0), (230 * M, 1000 * M, 47.0))},
    "CISPR 32 A radiated 3 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                                "points": _steps((30 * M, 230 * M, 50.0), (230 * M, 1000 * M, 57.0))},
    "CISPR 32 B conducted QP": {"unit": "dBuV", "detector": "quasi-peak", "points": _conducted(66.0, 56.0, 56.0, 60.0, 0)},
    "CISPR 32 B conducted AV": {"unit": "dBuV", "detector": "average", "points": _conducted(56.0, 46.0, 46.0, 50.0, 0)},
    "CISPR 32 A conducted QP": {"unit": "dBuV", "detector": "quasi-peak",
                                "points": [(150e3, 79.0), (500e3, 79.0), (500e3, 73.0), (30 * M, 73.0)]},
    "CISPR 32 A conducted AV": {"unit": "dBuV", "detector": "average",
                                "points": [(150e3, 66.0), (500e3, 66.0), (500e3, 60.0), (30 * M, 60.0)]},
    "FCC 15 B radiated 3 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                              "points": _steps((30 * M, 88 * M, 40.0), (88 * M, 216 * M, 43.5), (216 * M, 960 * M, 46.0))},
    "FCC 15 A radiated 10 m": {"unit": "dBuV/m", "detector": "quasi-peak",
                               "points": _steps((30 * M, 88 * M, 39.0), (88 * M, 216 * M, 43.5), (216 * M, 960 * M, 46.4))},
}

def get(name: str, offset: float = 0.0) -> tuple[list[tuple[float, float]], str, str]:
    """(points, unit, detector) of the limit `name`, every level moved by `offset` dB (negative: a margin under it)"""
    if name not in LIMITS:
        raise ValueError(f"unknown limit {name!r}, one of: {', '.join(LIMITS)}")
    lim = LIMITS[name]
    return [(f, v + offset) for f, v in lim["points"]], lim["unit"], lim["detector"]
