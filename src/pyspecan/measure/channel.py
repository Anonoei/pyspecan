"""Channel measurements on a linear power density (power per Hz) and its frequency axis"""
import numpy as np


def _df(freqs: np.ndarray) -> float:
    return float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0

def _widths(freqs: np.ndarray, widths=None) -> np.ndarray:
    """The width of each bin [Hz]: `widths` on a grid whose bins differ (a segmented sweep), else the one spacing of `freqs`"""
    if widths is None:
        return np.full(len(freqs), _df(freqs))
    return np.asarray(widths, dtype=float)

def _weights(freqs: np.ndarray, lo: float, hi: float, widths=None) -> np.ndarray:
    """Fraction of each bin [f-w/2, f+w/2] that lies inside [lo, hi]"""
    w = _widths(freqs, widths)
    a = np.maximum(freqs - w / 2, lo)
    b = np.minimum(freqs + w / 2, hi)
    return np.clip(b - a, 0.0, None) / w

def band_power(density_lin: np.ndarray, freqs: np.ndarray, lo: float, hi: float, widths=None) -> float | np.ndarray:
    """Power in [lo, hi] Hz: the density integrated over the band (partial edge bins weighted).
    `density_lin` may be (k, n), then k powers are returned. `widths`: each bin's width, when they differ"""
    density_lin = np.asarray(density_lin, dtype=float)
    freqs = np.asarray(freqs, dtype=float)
    w = _widths(freqs, widths)
    out = np.sum(density_lin * _weights(freqs, lo, hi, w) * w, axis=-1)
    return float(out) if out.ndim == 0 else out

def raised_cosine(freqs: np.ndarray, center: float, rate: float, alpha: float) -> np.ndarray:
    """The power response of a root raised cosine filter of symbol (or chip) rate `rate` and roll-off `alpha` centred on
    `center`: 1 inside (1 - alpha) * rate / 2, a half cosine down to 0 at (1 + alpha) * rate / 2. Its noise bandwidth is
    `rate`, so a density through it integrates to the power the receive filter of the standard passes"""
    if not 0.0 < alpha <= 1.0:
        raise ValueError("the roll-off is over 0 and at most 1")
    f = np.abs(np.asarray(freqs, dtype=float) - center)
    lo, hi = (1 - alpha) * rate / 2, (1 + alpha) * rate / 2
    return np.where(f <= lo, 1.0, np.where(f >= hi, 0.0, 0.5 * (1 + np.cos(np.pi / (alpha * rate) * (f - lo)))))

def filtered_power(density_lin, freqs, center: float, bw: float, alpha: float | None = None, widths=None) -> float:
    """Power in the channel at `center` of width `bw`: the band's own (a rectangle) or, with a roll-off `alpha`, through the
    root raised cosine filter of a standard measured that way (WCDMA's ACLR, NR's)"""
    if alpha is None:
        return float(band_power(density_lin, freqs, center - bw / 2, center + bw / 2, widths)) # one channel: a float
    freqs = np.asarray(freqs, dtype=float)
    return float(np.sum(np.asarray(density_lin, dtype=float) * raised_cosine(freqs, center, bw, alpha) * _widths(freqs, widths)))

def acpr(density_lin, freqs, center: float, bw: float, offsets, adj_bw: float | None = None, alpha: float | None = None, widths=None):
    """Main channel power and the power of each +/- offset channel relative to it, through a root raised cosine filter
    of roll-off `alpha` when given (a rectangle otherwise).

    Returns (main_power, lower_dbc, upper_dbc), the dBc arrays are aligned with `offsets`.
    """
    adj_bw = bw if adj_bw is None else adj_bw
    main = filtered_power(density_lin, freqs, center, bw, alpha, widths)
    def rel(c):
        p = filtered_power(density_lin, freqs, c, adj_bw, alpha, widths)
        return 10.0 * np.log10(max(p, 1e-30) / max(main, 1e-30))
    offsets = [abs(float(o)) for o in offsets]
    lower = np.array([rel(center - o) for o in offsets])
    upper = np.array([rel(center + o) for o in offsets])
    return main, lower, upper

def carrier_centers(center: float, carriers: int, spacing: float) -> np.ndarray:
    """The centres of `carriers` equally spaced carriers, symmetric about `center`"""
    return center + (np.arange(carriers) - (carriers - 1) / 2) * spacing

def aclr(density_lin, freqs, center: float, bw: float, carriers: int, spacing: float, offsets, adj_bw: float | None = None,
         alpha: float | None = None, widths=None):
    """Adjacent channel leakage of a multicarrier signal: `carriers` carriers of `bw` spaced `spacing` apart about `center`,
    and the power of each +/- offset channel relative to the whole of them. An offset is measured from the centre of the
    outermost carrier on that side, so one carrier is `acpr`.

    Returns (carrier_powers, total_power, lower_dbc, upper_dbc), the dBc arrays are aligned with `offsets`.
    """
    adj_bw = bw if adj_bw is None else adj_bw
    centers = carrier_centers(center, carriers, spacing)
    powers = np.array([filtered_power(density_lin, freqs, c, bw, alpha, widths) for c in centers])
    total = float(powers.sum())
    def rel(c):
        p = filtered_power(density_lin, freqs, c, adj_bw, alpha, widths)
        return 10.0 * np.log10(max(p, 1e-30) / max(total, 1e-30))
    offsets = [abs(float(o)) for o in offsets]
    lower = np.array([rel(centers[0] - o) for o in offsets])
    upper = np.array([rel(centers[-1] + o) for o in offsets])
    return powers, total, lower, upper

def obw(density_lin, freqs, lo: float, hi: float, pct: float = 99.0, widths=None) -> tuple[float, float, float]:
    """Occupied bandwidth: the span containing pct% of the power in [lo, hi], with equal tails.

    Returns (f_low, f_high, total_power).
    """
    density_lin = np.asarray(density_lin, dtype=float)
    freqs = np.asarray(freqs, dtype=float)
    w = _widths(freqs, widths)
    p = density_lin * _weights(freqs, lo, hi, w) * w
    total = float(p.sum())
    if total <= 0 or len(freqs) < 2:
        return lo, hi, total
    cum = np.concatenate(([0.0], np.cumsum(p)))
    edges = np.concatenate((freqs - w / 2, [freqs[-1] + w[-1] / 2]))
    tail = (1.0 - pct / 100.0) / 2.0
    f_lo = float(np.interp(tail * total, cum, edges))
    f_hi = float(np.interp((1.0 - tail) * total, cum, edges))
    return f_lo, f_hi, total

def xdb_bw(y_db, freqs, peak_i: int, x: float = 26.0) -> tuple[float, float]:
    """The -x dB bandwidth around bin `peak_i` -> (f_low, f_high), linearly interpolated.
    A side that never falls x dB below the peak ends at the edge of the axis."""
    y_db = np.asarray(y_db, dtype=float)
    freqs = np.asarray(freqs, dtype=float)
    level = y_db[peak_i] - x
    def edge(step):
        i = peak_i
        while 0 <= i + step < len(y_db):
            nxt = i + step
            if y_db[nxt] < level:
                t = (y_db[i] - level) / (y_db[i] - y_db[nxt])
                return float(freqs[i] + t * (freqs[nxt] - freqs[i]))
            i = nxt
        return float(freqs[i])
    return edge(-1), edge(1)
