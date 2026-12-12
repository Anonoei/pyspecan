"""Checks of a receiver from measurements made with a known stimulus: level, linearity, frequency, filter, flatness, noise
floor and detector response. Each takes the readings (and what the reference stimulus is good to) and returns a `Result`.
The limits are arguments: they come from the standard or the specification you verify against, in its edition, not from
here"""
from dataclasses import replace

import numpy as np

from ..measure import poi
from .judge import Result, judge


def _arr(x, name: str, minimum: int = 1) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    if a.ndim != 1 or len(a) < minimum:
        raise ValueError(f"{name} is a list of at least {minimum} numbers")
    return a

def level_accuracy(measured_db: float, applied_db: float, tol_db: float, applied_u_db: float = 0.0, measured_u_db: float = 0.0,
                   freq_hz: float | None = None) -> Result:
    """The level read for a source of known level (both in dBm, or the same unit): the error must be within +- `tol_db`.
    `applied_u_db` is the source's standard uncertainty (from its calibration certificate), `measured_u_db` the reading's own
    scatter"""
    at = "" if freq_hz is None else f" at {freq_hz:g} Hz"
    return judge("level accuracy", f"level error within +-{tol_db:g} dB{at}", measured_db - applied_db, "dB",
                 float(np.hypot(applied_u_db, measured_u_db)), -tol_db, tol_db,
                 f"read {measured_db:.3f}, applied {applied_db:.3f}")

def level_linearity(applied_db, measured_db, tol_db: float, ref: int = 0, u_db: float = 0.0) -> Result:
    """The readings against the applied levels, each change from the point `ref` compared with the applied change: the worst
    departure must be within +- `tol_db`. The detail names where the reading falls 1 dB under the line, the 1 dB compression"""
    a, m = _arr(applied_db, "applied levels", 2), _arr(measured_db, "measured levels", 2)
    if len(a) != len(m):
        raise ValueError("applied and measured levels are the same length")
    if not 0 <= ref < len(a):
        raise ValueError(f"the reference point {ref} is not one of the {len(a)} levels")
    d = (m - m[ref]) - (a - a[ref])
    k = int(np.argmax(np.abs(d)))
    comp = np.nonzero(d <= -1.0)[0]
    note = f"worst at {a[k]:g} applied" + (f"; 1 dB compression at {a[comp[0]]:g}" if len(comp) else "; no 1 dB compression in the range")
    return judge("level linearity", f"departure from a straight line within +-{tol_db:g} dB over {a.min():g} to {a.max():g}",
                 float(d[k]), "dB", u_db, -tol_db, tol_db, note)

def frequency_accuracy(measured_hz: float, applied_hz: float, tol_ppm: float, applied_ppm: float = 0.0, sigma_hz: float = 0.0) -> Result:
    """The frequency read for a source of known frequency: the error in ppm must be within +- `tol_ppm`. `applied_ppm` is the
    source's standard uncertainty and `sigma_hz` the count's own (`Count.sigma`)"""
    if not applied_hz > 0:
        raise ValueError("the applied frequency is above 0")
    u = float(np.hypot(applied_ppm, sigma_hz / applied_hz * 1e6))
    return judge("frequency accuracy", f"frequency error within +-{tol_ppm:g} ppm at {applied_hz:g} Hz",
                 (measured_hz - applied_hz) / applied_hz * 1e6, "ppm", u, -tol_ppm, tol_ppm,
                 f"read {measured_hz:.3f} Hz, applied {applied_hz:.3f} Hz")

def bandwidth(freqs_hz, levels_db, nominal_hz: float, drop_db: float = 6.0, tol: float = 0.1, u_hz: float = 0.0) -> Result:
    """A filter's response measured at `freqs_hz` (a tone stepped across it): its width `drop_db` under the peak (6 for a
    CISPR band) must be within `tol` (a fraction) of the nominal"""
    f, y = _arr(freqs_hz, "frequencies", 3), _arr(levels_db, "levels", 3)
    if len(f) != len(y):
        raise ValueError("frequencies and levels are the same length")
    order = np.argsort(f)
    f, y = f[order], y[order]
    k = int(np.argmax(y))
    level = y[k] - drop_db
    def cross(idx):
        for i, j in zip(idx[:-1], idx[1:]):
            if (y[i] - level) * (y[j] - level) <= 0 and y[i] != y[j]:
                return f[i] + (level - y[i]) * (f[j] - f[i]) / (y[j] - y[i])
        raise ValueError(f"the response does not fall {drop_db:g} dB on both sides of its peak within the frequencies measured")
    width = cross(list(range(k, len(f)))) - cross(list(range(k, -1, -1)))
    return judge("filter bandwidth", f"{drop_db:g} dB bandwidth within {tol * 100:g} % of {nominal_hz:g} Hz", width, "Hz", u_hz,
                 nominal_hz * (1 - tol), nominal_hz * (1 + tol), f"peak at {f[k]:g} Hz")

def flatness(freqs_hz, levels_db, tol_db: float, u_db: float = 0.0) -> Result:
    """The response across a band, from readings of a flat source: half the spread must be within +- `tol_db`"""
    f, y = _arr(freqs_hz, "frequencies", 2), _arr(levels_db, "levels", 2)
    if len(f) != len(y):
        raise ValueError("frequencies and levels are the same length")
    return judge("flatness", f"response within +-{tol_db:g} dB over {f.min():g} to {f.max():g} Hz", float((y.max() - y.min()) / 2), "dB",
                 u_db, None, tol_db, f"spread {y.max() - y.min():.3f} dB")

def noise_floor(levels_db, limit_db: float, u_db: float = 0.0, what: str = "noise floor") -> Result:
    """The mean of readings with the input terminated (in the unit of the limit) must be at most `limit_db`"""
    y = _arr(levels_db, "levels")
    return judge(what, f"{what} at most {limit_db:g}", float(np.mean(y)), "dB", float(np.hypot(u_db, np.std(y, ddof=1) / np.sqrt(len(y)) if len(y) > 1 else u_db)),
                 None, limit_db, f"{len(y)} readings")

def pulse_response(prf_hz, reading_db, reference_db, tol_db: float, ref: int = 0, u_db: float = 0.0, detector: str = "quasi-peak") -> Result:
    """A detector's reading of a pulse train of fixed level at several repetition rates, against the response the standard
    gives (`reference_db`, from its table or curve, in the same order). Both are taken relative to the rate `ref`; the
    worst difference must be within +- `tol_db`"""
    p, r, c = _arr(prf_hz, "rates", 2), _arr(reading_db, "readings", 2), _arr(reference_db, "reference responses", 2)
    if not len(p) == len(r) == len(c):
        raise ValueError("rates, readings and reference responses are the same length")
    if not 0 <= ref < len(p):
        raise ValueError(f"the reference rate {ref} is not one of the {len(p)} rates")
    d = (r - r[ref]) - (c - c[ref])
    k = int(np.argmax(np.abs(d)))
    return judge(f"{detector} pulse response", f"{detector} response to pulse rate within +-{tol_db:g} dB of the reference",
                 float(d[k]), "dB", u_db, -tol_db, tol_db, f"worst at {p[k]:g} Hz, relative to {p[ref]:g} Hz")

def poi_claim(required_s: float, fs: float, nfft: int, overlap: float, win: str, tol_db: float = 1.0, frame_time_s: float | None = None,
              lost_samples: int | None = None, loss_detection: str = "none") -> list[Result]:
    """Whether a real-time analyzer may claim to see every burst of `required_s` seconds to within `tol_db`: three results.
    The analysis (`measure.poi`: the window, the overlap) must see such a burst wherever it falls; the frames must be computed
    as fast as they come (`frame_time_s`, the time one takes, against the time between them); and no samples may have been
    lost (`lost_samples` counted by the source). Samples are only known to be whole if the source can see every loss: any
    `loss_detection` (pysdrlib's `caps.loss_detection`) other than "complete" leaves the last one inconclusive, since an
    unseen loss would void the claim"""
    need = poi.min_duration(fs, nfft, overlap, win, tol_db)
    out = [judge("POI analysis", f"bursts of {required_s:g} s read within {tol_db:g} dB: the analysis sees {need:g} s and up",
                 need, "s", 0.0, None, required_s, f"{win} window, {nfft} points, overlap {overlap:g}")]
    gap = nfft * (1 - overlap) / fs
    if frame_time_s is None:
        out.append(Result("POI real time", "a frame is computed before the next arrives", float("nan"), "s", 0.0, None, gap,
                          "inconclusive", float("nan"), "the time of a frame was not measured"))
    else:
        out.append(judge("POI real time", f"a frame is computed within the {gap:g} s between frames", frame_time_s, "s", 0.0, None, gap))
    if lost_samples is None:
        lost = Result("POI no gaps", "no samples lost", float("nan"), "samples", 0.0, None, 0.0, "inconclusive", float("nan"), "the loss was not counted")
    else:
        lost = judge("POI no gaps", "no samples lost", float(lost_samples), "samples", 0.0, None, 0.0, f"loss detection: {loss_detection}")
        if lost.verdict == "pass" and loss_detection != "complete":
            lost = replace(lost, verdict="inconclusive", detail=f"loss detection is {loss_detection!r}: a loss the source can't see would void the claim")
    return out + [lost]

def limit(name: str, measured: float, unit: str, lo: float | None = None, hi: float | None = None, u: float = 0.0) -> Result:
    """Any value against a limit (a harmonic level, a spurious response, an image rejection)"""
    bounds = " and ".join(([f"at least {lo:g}"] if lo is not None else []) + ([f"at most {hi:g}"] if hi is not None else []))
    return judge(name, f"{name} {bounds} {unit}", measured, unit, u, lo, hi)

CHECKS = {f.__name__: f for f in (level_accuracy, level_linearity, frequency_accuracy, bandwidth, flatness, noise_floor,
                                  pulse_response, limit, poi_claim)}
