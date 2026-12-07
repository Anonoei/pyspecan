"""EMI pre-compliance math: segments, a CISPR 6 dB filter, quasi-peak and average readings, and the margin to a limit

    python examples/emi.py

The EMI Scan plot does this on a live radio (a sweep through the bands, then a dwell on each peak). Here the same pieces on
a synthetic spectrum: a narrowband emitter and a pulsed one, read as a receiver would.
"""
import numpy as np

from pyspecan.measure import cispr, limits
from pyspecan.plots.sweep import parse_segments


def main():
    # a sweep in segments: band B below 30 MHz, band C/D above, each with its own filter and no measurement between them
    segs = parse_segments("150k-30M:cispr-b;30M-1G:cispr-cd;1G-3G:1M")
    assert [s.band for s in segs] == ["B", "C/D", None] and segs[2].rbw == 1e6
    print("segments:", [(s.start, s.stop, s.band or s.rbw) for s in segs])

    # a spectrum in 10 kHz bins, in dBuV per bin: a 40 dBuV carrier at 100 MHz in a noise floor
    df, freqs = 10e3, 90e6 + 10e3 * np.arange(2001)
    level = np.full(len(freqs), 5.0)
    level[1000] = 40.0
    through = cispr.apply(level, df, cispr.band_for(100e6).bw6, rbw=df) # the 120 kHz filter's reading
    assert abs(through[1000] - 40.0) < 0.5 # the carrier reads its level at the filter's center
    assert through[1000 + 6] < through[1000] - 5.5 # and 6 dB down at half the bandwidth (60 kHz)
    print(f"the carrier reads {through[1000]:.1f} dBuV, the floor {through[200]:.1f} dBuV through the filter")

    # a final measurement: the envelope at the carrier's frequency every 50 us, steady against pulsed
    steady = cispr.readings(np.full(4000, 40.0), 50e-6, 100e6)
    pulsed = np.full(4000, 5.0)
    pulsed[::200] = 40.0
    pulses = cispr.readings(pulsed, 50e-6, 100e6)
    assert steady["average"] > 39.9 and steady["quasi-peak"] > 39.9
    assert pulses["peak"] == 40.0 and pulses["average"] < pulses["quasi-peak"] < pulses["peak"]
    print("pulsed:", {k: round(v, 1) for k, v in pulses.items()})

    # against the limit: CISPR 32 class B radiated at 10 m, with 6 dB of margin kept
    points, unit, detector = limits.get("CISPR 32 B radiated 10 m", -6.0)
    limit = float(np.interp(100e6, [f for f, _ in points], [v for _, v in points]))
    margin = limit - pulses[detector]
    print(f"{unit} limit {limit:.1f} on the {detector}: margin {margin:+.1f} dB, {'PASS' if margin >= 0 else 'FAIL'}")
    assert margin < 0 and limit == 24.0 # 30 dBuV/m less the 6 dB, and the pulsed emitter is over it

if __name__ == "__main__":
    main()
