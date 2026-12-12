"""Verify a receiver: the self-checks, readings judged against requirements with the source's uncertainty, and a report

    python examples/verify.py

The self-checks run pyspecan's own math against what is true by construction. Then readings a laboratory would take (a
generator stepped through levels, a filter swept with a tone, a frequency standard) are judged against requirements, here
made up for the demonstration: a reading the generator's uncertainty can't separate from the limit is "inconclusive", not a
pass. The report is written with the setup you state, a digest shows it was changed, and it says it is not a certificate.
"""
import json

import numpy as np

from pyspecan.verify import checks, overall, report, selftest
from pyspecan.verify.cli import evaluate


def main():
    own = selftest.run()
    assert overall(own) == "pass", [r.check for r in own if r.verdict != "pass"]

    levels = np.arange(-70.0, -9.0, 10.0)                 # applied dBm, stepped
    read = levels + 0.05 * np.sin(levels)                 # what the receiver reported, a little off
    read[-1] -= 0.4                                       # compressing at the top
    offsets = np.linspace(-10e3, 10e3, 201)
    response = -6.0 * (2 * offsets / 9.1e3) ** 2          # a 9.1 kHz filter, measured with a tone
    results = [
        checks.level_accuracy(-29.93, -30.0, tol_db=0.5, applied_u_db=0.15, freq_hz=100e6),
        checks.level_accuracy(-29.58, -30.0, tol_db=0.5, applied_u_db=0.15, freq_hz=900e6),  # inside, but the source can't say
        checks.level_linearity(levels, read, tol_db=0.5, ref=2),
        checks.frequency_accuracy(100e6 + 40.0, 100e6, tol_ppm=1.0, applied_ppm=0.01, sigma_hz=0.5),
        checks.bandwidth(offsets, response, nominal_hz=9e3, tol=0.05),
        checks.noise_floor([-112.0, -111.5, -112.4, -111.8], limit_db=-100.0),
    ]
    assert [r.verdict for r in results] == ["pass", "inconclusive", "pass", "pass", "pass", "pass"]

    rep = report.build(own + results, {"instrument": "example receiver", "operator": "example",
                                       "reference": "generator, certificate 0000, calibrated 2026-01-01"})
    text = report.dumps(rep)
    assert report.loads(text)["overall"] == "inconclusive"                     # one reading could not be decided
    assert "not an accreditation" in report.html_page(rep)
    try:
        report.loads(text.replace('"inconclusive"', '"pass"', 1))              # a changed report is found out
    except ValueError as e:
        assert "digest" in str(e)
    else:
        raise AssertionError("a changed report was accepted")

    # the same checks from a file of readings, as `python -m pyspecan evaluate readings.json` reads it
    spec = json.loads(json.dumps({"meta": {"instrument": "example"}, "checks": [
        {"check": "level_accuracy", "args": {"measured_db": -29.93, "applied_db": -30.0, "tol_db": 0.5}},
        {"check": "limit", "args": {"name": "second harmonic", "measured": -52.0, "unit": "dBc", "hi": -40.0}}]}))
    again, meta = evaluate(spec)
    assert overall(again) == "pass" and meta["instrument"] == "example"
    print(report.text(rep).splitlines()[0])

if __name__ == "__main__":
    main()
