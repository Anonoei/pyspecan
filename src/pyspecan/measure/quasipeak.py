"""CISPR style weighting detectors: quasi-peak and CISPR average, per bin, over the frames of a trace

A frame is a measurement of every bin's envelope, `dt` seconds after the one before. The quasi-peak detector charges
towards a stronger input with its charge time constant and discharges with its discharge time constant when the input is
weaker, so a slow pulse train reads below its peak and a fast one close to it, and a steady carrier reads its peak. The
meter then smooths that with its own time constant. The CISPR average detector is the meter's smoothing of the envelope
alone. The time constants are CISPR 16-1-1's for each band, with the RBW it asks for.

This is the detector's behaviour in its time constants, as an approximation: a calibrated receiver is checked against
the standard's pulse response curves, and this is not."""
from dataclasses import dataclass

import numpy as np

from .units import db_to_lin, lin_to_db


@dataclass(frozen=True)
class Band:
    name: str
    lo: float        # Hz, the band's start
    rbw: float       # Hz the standard measures it with
    charge: float    # s, quasi-peak detector charge time constant
    discharge: float # s, quasi-peak detector discharge time constant
    meter: float     # s, the meter's time constant

BANDS = (
    Band("A", 9e3, 200.0, 45e-3, 500e-3, 160e-3),
    Band("B", 150e3, 9e3, 1e-3, 160e-3, 160e-3),
    Band("C/D", 30e6, 120e3, 1e-3, 550e-3, 100e-3),
)
NAMES = tuple(b.name for b in BANDS)

def band_for(freq: float, name: str = "auto") -> Band:
    """CISPR band `name` (A, B, C/D), or for "auto" the band `freq` [Hz] falls in (below 9 kHz is A, the lowest)"""
    if name != "auto":
        return BANDS[NAMES.index(name)]
    hit = BANDS[0]
    for b in BANDS:
        if freq >= b.lo:
            hit = b
    return hit

class Weighting:
    """Per bin quasi-peak or CISPR average of the rows fed to it: `update` takes (k, n) rows of dB, `dt` seconds apart,
    and returns the reading in dB after the last"""
    def __init__(self, kind: str, band: Band, dt: float):
        if kind not in ("quasi-peak", "average"):
            raise ValueError(f"unknown weighting {kind!r}")
        if not dt > 0:
            raise ValueError("dt is the time between rows, above 0")
        self.kind, self.band, self.dt = kind, band, dt
        self._charge = 1.0 - np.exp(-dt / band.charge)
        self._discharge = np.exp(-dt / band.discharge)
        self._meter = 1.0 - np.exp(-dt / band.meter)
        self._det: np.ndarray | None = None
        self._out: np.ndarray | None = None
        self.n = 0 # rows taken in

    def update(self, rows_db: np.ndarray) -> np.ndarray:
        rows = np.sqrt(db_to_lin(np.atleast_2d(np.asarray(rows_db, dtype=float)))) # the envelope, a voltage
        if self._det is not None and len(self._det) != rows.shape[-1]:
            self._det = self._out = None
            self.n = 0
        for v in rows:
            if self._det is None:
                self._det, self._out = v.copy(), v.copy() # the first row is what it saw so far
            else:
                assert self._out is not None # set with _det
                if self.kind == "quasi-peak":
                    up = v > self._det
                    self._det = np.where(up, self._det + (v - self._det) * self._charge, self._det * self._discharge)
                    src = self._det
                else:
                    src = v
                self._out = self._out + (src - self._out) * self._meter
            self.n += 1
        assert self._out is not None # at least one row came in
        return lin_to_db(self._out ** 2)
