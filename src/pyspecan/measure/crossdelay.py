"""Delay between two receivers' samples of the same signal: the cross correlation, plain or phase transform weighted

`correlation(a, b)` returns the correlation at every lag (in samples; positive: `b` is `a` delayed by that much). The peak,
refined by a parabola through its neighbours, is the delay to a fraction of a sample. The phase transform (PHAT) whitens
the cross spectrum before the inverse transform, so a wideband signal gives a sharp peak whatever its spectrum, and
a narrow one is not let broaden it. `peak_ratio` says how far the peak stands over the rest (a delay with no peak
is not one). For two channels of one radio (same clock and sample rate) the delay is the path difference over the
speed of light, which an antenna spacing turns into an angle of arrival (`angle`)."""
import numpy as np

C = 299_792_458.0


def correlation(a: np.ndarray, b: np.ndarray, phat: bool = True, oversample: int = 1) -> tuple[np.ndarray, np.ndarray]:
    """(lags, values): the circular cross correlation of `a` and `b` (the same length) at every lag from -n/2 to n/2 in
    samples. `oversample`: the cross spectrum is padded with zeros before the inverse transform, which interpolates the
    correlation (a band limited one exactly): `oversample` points a sample, so a peak between samples is found at its place"""
    a, b = np.asarray(a), np.asarray(b)
    n = min(len(a), len(b))
    if n < 16:
        raise ValueError("a delay needs at least sixteen samples")
    fa, fb = np.fft.fft(a[:n]), np.fft.fft(b[:n])
    cross = np.conj(fa) * fb # b = a delayed by d: fb = fa e^{-j w d}: its inverse transform peaks at +d
    if phat:
        cross = cross / np.maximum(np.abs(cross), 1e-30 * max(float(np.abs(cross).max()), 1e-300))
    over = max(1, int(oversample))
    if over > 1:
        shifted = np.fft.fftshift(cross)
        padded = np.zeros(n * over, dtype=shifted.dtype)
        start = (n * over - n) // 2
        padded[start:start + n] = shifted
        cross = np.fft.ifftshift(padded)
    r = np.abs(np.fft.fftshift(np.fft.ifft(cross)))
    return (np.arange(n * over) - (n * over) // 2) / over, r


def peak(lags: np.ndarray, r: np.ndarray, within: int | None = None) -> tuple[float, float, float]:
    """(lag in samples, its height, peak ratio): the strongest value (within +-`within` samples), refined by a parabola;
    the ratio is that height over the mean of the rest"""
    r = np.asarray(r, dtype=np.float64)
    keep = np.ones(len(r), bool) if within is None else np.abs(lags) <= within
    i = int(np.argmax(np.where(keep, r, -np.inf)))
    lag, height = float(lags[i]), float(r[i])
    if 0 < i < len(r) - 1:
        a, b, c = r[i - 1], r[i], r[i + 1]
        den = a - 2 * b + c
        if den != 0:
            d = 0.5 * (a - c) / den
            lag, height = lag + d * float(lags[1] - lags[0]), float(b - 0.25 * (a - c) * d)
    rest = np.delete(r, i)
    return lag, height, height / max(float(rest.mean()), 1e-300)


def angle(delay_s: float, spacing: float) -> float | None:
    """Angle of arrival (degrees from broadside) of a plane wave that reaches the second antenna `delay_s` after the first, for
    antennas `spacing` metres apart; None when the delay is longer than the spacing allows (a path difference over it)"""
    s = C * delay_s / spacing
    return float(np.degrees(np.arcsin(s))) if abs(s) <= 1.0 else None
