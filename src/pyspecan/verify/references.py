"""Reference values to verify against

CISPR 16-1-1 gives the quasi-peak detector's pulse response: the level of a pulse train, relative to the same detector's
reading for a pulse train at the band's reference repetition rate, that gives the same reading, with a tolerance. A
slower train needs a stronger pulse for the same reading, so the figures rise as the rate falls.

**Where these came from, and what they are not.** The standard's table is not freely available, and these values are not
from it: they are a transcription from a secondary source, unverified, and they agree with what other secondary sources
print. A verification record made with them says so (`SOURCE`). A verification that matters is made against Table 2 of the
edition of the standard you hold: `load` reads it from a json file, and `checks.pulse_response` takes any reference.
The detector the weighting models is the one Krug, Braun and Russer define (Advances in Radio Science 2, 2004).
"""
from dataclasses import dataclass

SOURCE = "CISPR 16-1-1 pulse response of quasi-peak receivers, transcribed from a secondary source: unverified, check Table 2 of your edition"

@dataclass(frozen=True)
class PulseReference:
    band: str
    ref_prf: float                                   # the rate every response is relative to [Hz]
    points: tuple[tuple[float, float, float], ...]   # (rate [Hz], relative response [dB], tolerance +- [dB])

def load(path) -> dict[str, "PulseReference"]:
    """A pulse response table from a json file, to verify against the standard you hold instead of the transcription below:
    {"A": {"ref_prf": 25, "points": [[100, -4.0, 1.0], ...]}, "B": {...}} with each point (rate [Hz], response [dB], tolerance
    +- [dB]). ValueError names what is wrong"""
    import json
    import pathlib
    try:
        raw = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: not valid json: {e}") from None
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{path}: expected an object of bands (A, B, C/D) to {{\"ref_prf\", \"points\"}}")
    out = {}
    for band, spec in raw.items():
        if band not in CISPR_QP_PULSE:
            raise ValueError(f"{path}: no band {band!r}: the bands are {', '.join(CISPR_QP_PULSE)}")
        try:
            points = tuple((float(r), float(db), float(tol)) for r, db, tol in spec["points"])
            ref = float(spec["ref_prf"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f'{path}: band {band!r} needs "ref_prf" and "points": [[rate, dB, tolerance], ...]') from None
        if not ref > 0 or not points or any(r <= 0 or tol <= 0 for r, _, tol in points):
            raise ValueError(f"{path}: band {band!r}: rates and tolerances are above 0 and there is at least one point")
        out[band] = PulseReference(band, ref, points)
    return out

CISPR_QP_PULSE = {
    "A": PulseReference("A", 25.0, ((100.0, -4.0, 1.0), (60.0, -3.0, 1.0), (10.0, 4.0, 1.0), (5.0, 7.5, 1.5), (2.0, 13.0, 2.0), (1.0, 17.0, 2.0))),
    "B": PulseReference("B", 100.0, ((1000.0, -4.5, 1.0), (20.0, 6.5, 1.0), (10.0, 10.0, 1.5), (5.0, 13.5, 2.0), (2.0, 20.5, 2.0), (1.0, 22.5, 2.0))),
    "C/D": PulseReference("C/D", 100.0, ((1000.0, -8.0, 1.0), (20.0, 9.0, 1.0), (10.0, 14.0, 1.5))),
}
