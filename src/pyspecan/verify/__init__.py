"""Verification: showing, with a record, that a receiver measures what it says it does

pyspecan is not a calibrated receiver and this package does not make it one. What it does is make the checks a laboratory
would run, and keep the evidence: each check compares a measurement made with a known stimulus against a requirement, with
the stimulus's uncertainty in the decision, and the report lists them with the setup and the reference equipment you state.
Three layers, each usable alone:

- `selftest.run()` checks pyspecan's own math (the CISPR filter's shape, the detectors, the counter, the power meter, the
  lock-in) against what is true by construction. It needs no radio.
- `checks` (`CHECKS`) judges readings you made: level accuracy and linearity, frequency, filter bandwidth, flatness, noise
  floor, detector pulse response, any limit. The limits are arguments, taken from the standard or specification in the
  edition you verify against: none are built in, so nothing here claims a number the standard does not.
- `report` writes the results as json, text or one html page, with the environment and your notes (instrument, serial,
  operator, the reference equipment and its certificates) and a SHA-256 digest that shows a later change.

A result **passes** when the measurement plus or minus `K` (2) standard uncertainties is inside its limits, **fails** when it
is wholly outside, and is **inconclusive** when a limit lies within it (`judge`): a measurement too uncertain to decide is
not called a pass. The report is a self-verification record, and says so: it is not an accreditation and does not state
compliance with a standard.

    python -m pyspecan selftest [--radio NAME] [--json f] [--html f] [--text f]
    python -m pyspecan evaluate readings.json [--json f] [--html f]
    python -m pyspecan check report.json            # does the digest still match?

A readings file is `{"meta": {...}, "checks": [{"check": "level_accuracy", "args": {...}}, ...]}`; `args` are the check's
keyword arguments (`pyspecan.verify.CHECKS`). The pieces:

| Module | What |
|---|---|
| `judge` | `Result`, `judge`, `overall`, `K` |
| `checks` | the checks on measured readings |
| `selftest` | the checks on pyspecan's own math |
| `traceability` | `radio(dev)`: a pysdrlib radio's locks, calibration age and drift, loss detection, as facts and results |
| `report` | `build`, `dumps`, `loads` (verifies the digest), `text`, `html_page` |
"""
from . import checks, references, report, selftest, traceability
from .checks import CHECKS
from .judge import K, Result, judge, overall

__all__ = ["CHECKS", "K", "Result", "checks", "judge", "overall", "references", "report", "selftest", "traceability"]
