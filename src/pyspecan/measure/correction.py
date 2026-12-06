"""Per-frequency correction tables (an antenna factor, a cable's loss): dB against frequency, read from CSV"""
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Table:
    """`db` at each of `freq` [Hz] (strictly increasing), interpolated linearly between points and held at the ends"""
    freq: np.ndarray
    db: np.ndarray

    def at(self, freqs) -> np.ndarray:
        return np.interp(np.asarray(freqs, dtype=np.float64), self.freq, self.db)

    def covers(self, lo: float, hi: float) -> bool:
        return bool(self.freq[0] <= lo and hi <= self.freq[-1])

    def span(self) -> tuple[float, float]:
        return float(self.freq[0]), float(self.freq[-1])

_SUFFIX = {"k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}

def _hz(cell: str) -> float:
    cell = cell.strip()
    if cell[-2:].lower() == "hz":
        cell = cell[:-2].strip()
    return float(cell[:-1]) * _SUFFIX[cell[-1]] if cell and cell[-1] in _SUFFIX else float(cell)

def parse(text: str, name: str = "table") -> Table:
    """A table from lines of `frequency, dB` (a frequency in Hz or with a suffix like 30M; blank lines, `#` comments and
    one header line are skipped); raises ValueError naming the line when it can not be read or the frequencies do not
    increase"""
    freqs, dbs = [], []
    header_ok = True
    for no, line in enumerate(text.splitlines(), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        cells = [c.strip() for c in line.replace(";", ",").replace("\t", ",").split(",")]
        if len(cells) < 2:
            raise ValueError(f"{name} line {no}: expected 'frequency, dB', got {line!r}")
        try:
            f, d = _hz(cells[0]), float(cells[1])
        except (ValueError, KeyError):
            if header_ok and not freqs:
                header_ok = False # one header line
                continue
            raise ValueError(f"{name} line {no}: can not read {line!r} as 'frequency, dB'") from None
        header_ok = False
        if not np.isfinite(f) or not np.isfinite(d):
            raise ValueError(f"{name} line {no}: not a finite number")
        if freqs and f <= freqs[-1]:
            raise ValueError(f"{name} line {no}: frequencies must increase ({f:g} Hz after {freqs[-1]:g} Hz)")
        freqs.append(f)
        dbs.append(d)
    if not freqs:
        raise ValueError(f"{name} has no points")
    return Table(np.asarray(freqs), np.asarray(dbs))

_cache: dict[tuple[str, int], Table] = {}

def load(path: str) -> Table:
    """The table in the CSV file `path`, read again when the file changes"""
    p = Path(path).expanduser()
    try:
        key = (str(p), p.stat().st_mtime_ns)
        if key not in _cache:
            _cache.clear()
            _cache[key] = parse(p.read_text(), p.name)
    except OSError as e:
        raise ValueError(f"can not read the correction table {path!r}: {e.strerror or e}") from None
    return _cache[key]
