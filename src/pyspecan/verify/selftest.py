"""Checks of pyspecan's own measurement math against what is true by construction: a filter's shape, a detector on a steady
carrier and on a pulse train, the counter against a known tone, the power meter against a known level, the lock-in against a
tone under the noise. They need no radio and no source: they show the software does what it says, which is half of a
verification (the hardware is the other half: see `checks`). The signals are synthetic with fixed seeds, so a run repeats"""
import numpy as np

from ..measure import cispr, counter, lockin, powermeter, quasipeak
from .judge import Result, judge
from .references import CISPR_QP_PULSE, SOURCE


def _noisy_tone(f: float, amp: float, noise: float, n: int, fs: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n) / fs
    return amp * np.exp(2j * np.pi * f * t) + noise * (rng.normal(size=n) + 1j * rng.normal(size=n))

def filters() -> list[Result]:
    out = []
    for b in cispr.BANDS:
        out.append(judge(f"band {b.name} filter shape", "the filter is 6 dB down at half its 6 dB bandwidth, within 0.01 dB",
                         float(cispr.response_db(b.bw6 / 2, b.bw6)), "dB", 0.0, -6.01, -5.99))
        df = b.bw6 / 400
        f = np.arange(-4 * b.bw6, 4 * b.bw6, df)
        numeric = float(np.sum(10 ** (cispr.response_db(f, b.bw6) / 10)) * df)
        out.append(judge(f"band {b.name} noise bandwidth", "the noise bandwidth equals the integral of the response, within 0.1 %",
                         cispr.enbw(b.bw6) / numeric - 1, "ratio", 0.0, -1e-3, 1e-3))
    return out

def detectors() -> list[Result]:
    out = []
    for name, freq in (("A", 50e3), ("B", 1e6), ("C/D", 100e6)):
        steady = {k: float(v) for k, v in cispr.readings(np.full(4000, -20.0), 1e-3, freq).items() if v is not None}
        out.append(judge(f"band {name} detectors on a carrier", "quasi-peak and average read a steady carrier's peak, within 0.05 dB",
                         max(abs(steady["quasi-peak"] + 20.0), abs(steady["average"] + 20.0)), "dB", 0.0, None, 0.05))
        env = np.full(6000, -120.0)
        env[::10] = 0.0   # a pulse a frame, every tenth frame: 10 % duty
        r = {k: float(v) for k, v in cispr.readings(env, 1e-3, freq).items() if v is not None}
        out.append(judge(f"band {name} detector order", "peak > quasi-peak > average on a pulse train",
                         min(r["peak"] - r["quasi-peak"], r["quasi-peak"] - r["average"]), "dB", 0.0, 0.0, None,
                         f"quasi-peak {r['quasi-peak']:.2f}, average {r['average']:.2f} dB under a 0 dB peak"))
        out.append(judge(f"band {name} average of a pulse train", "the average reads the peak less 20 log10(1 / duty), within 0.6 dB",
                         r["average"] + 20.0, "dB", 0.0, -0.6, 0.6, "duty 10 %"))
    return out

def instruments() -> list[Result]:
    out = []
    fs, f0, n = 1e6, 123456.789, 1 << 16
    errs = []
    sigma = 0.0
    for seed in range(20):
        c = counter.count(_noisy_tone(f0, 0.1, 0.05, n, fs, seed), fs)
        errs.append(c.freq - f0)
        sigma = c.sigma
    out.append(judge("frequency counter", "the mean count over 20 blocks is within 3 standard errors of the tone",
                     float(np.mean(errs)), "Hz", sigma / np.sqrt(20), -3 * sigma / np.sqrt(20), 3 * sigma / np.sqrt(20),
                     f"block sigma {sigma:.3g} Hz, spread {np.std(errs, ddof=1):.3g} Hz"))
    out.append(judge("frequency counter spread", "the spread of the counts is within 1.6 times the stated sigma",
                     float(np.std(errs, ddof=1)) / sigma, "ratio", 0.0, None, 1.6))
    p = powermeter.power(0.5 * np.exp(2j * np.pi * 1e3 * np.arange(n) / fs), fs)
    out.append(judge("power meter", "a tone of amplitude 0.5 reads -6.02 dBFS, within 0.02 dB", p.average, "dBFS", 0.0, -6.04, -6.00))
    lk = lockin.lockin(_noisy_tone(50e3, 0.01, 0.1, n, fs, 5), fs, 50e3, 2e-3)
    out.append(judge("lock-in", "a tone 20 dB under the noise reads its amplitude 0.01 within 1.5 dB",
                     float(20 * np.log10(abs(np.mean(lk.x + 1j * lk.y)) / 0.01)), "dB", 0.0, -1.5, 1.5))
    return out

def _qp_reading(band: quasipeak.Band, prf: float, dt: float) -> float:
    """The quasi-peak detector's reading [dB] of unit pulses (one frame in 1 / (prf * dt), the rest empty): the highest the
    meter reaches in steady state, over the last two periods"""
    per = max(1, int(round(1.0 / (prf * dt))))
    n = int(max(3.0, 8.0 / prf) / dt)
    env = np.full(n, -200.0)
    env[::per] = 0.0
    w = quasipeak.Weighting("quasi-peak", band, dt)
    tail = min(n, 2 * per)
    w.update(env[:n - tail].reshape(-1, 1))
    return float(max(w.update(env[i:i + 1].reshape(-1, 1))[0] for i in range(n - tail, n)))

def pulse_response(dt: float | None = None, bands=None, rates=None, reference: dict | None = None) -> list[Result]:
    """pyspecan's quasi-peak weighting (`measure.quasipeak`) against the CISPR 16-1-1 pulse response (`references`): unit
    pulses at each rate, the pulse level that gives the reading of the band's reference rate (the response the standard
    tabulates), within its tolerance. `dt` is the time a frame stands for (by default the band's 1 / RBW, how wide a pulse through its filter is):
    the weighting steps once a frame, so the result depends on it, and the detail says which was used. `rates`
    keeps only those of the table. `reference` is a table (`references.load`) to use instead of the transcription: the standard you hold. These are the weighting's own results, and not a calibrated receiver's: they are the
    measure of how close an approximation it is, and a failure is a finding"""
    out = []
    table = CISPR_QP_PULSE if reference is None else reference
    for name in (bands or tuple(table)):
        ref = table[name]
        band = quasipeak.band_for(0.0, name)
        step = 1.0 / band.rbw if dt is None else dt   # a pulse through the band's filter is about this wide
        base = _qp_reading(band, ref.ref_prf, step)
        for prf, want, tol in ref.points:
            if rates is not None and prf not in rates:
                continue
            got = -(_qp_reading(band, prf, step) - base)   # the pulse needed for the same reading is the reading's inverse
            out.append(judge(f"band {name} quasi-peak pulse response", f"response at {prf:g} Hz relative to {ref.ref_prf:g} Hz within +-{tol:g} dB of {want:+g} dB",
                             got - want, "dB", 0.0, -tol, tol, f"read {got:+.1f} dB at a frame of {step:g} s; {SOURCE if reference is None else 'a table given with --reference'}"))
    return out

def run(characterize: bool = False, reference: dict | None = None) -> list[Result]:
    """Every self-check, in order; with `characterize` the quasi-peak pulse response against CISPR's too (slower, and a
    measure of an approximation, not a pass for the code)"""
    return filters() + detectors() + instruments() + (pulse_response(reference=reference) if characterize else [])
