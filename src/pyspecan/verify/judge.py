"""A requirement checked against a measurement: the verdict and the margin, with the measurement's uncertainty in it"""
import math
from dataclasses import asdict, dataclass

K = 2.0   # coverage factor: the expanded uncertainty is K standard uncertainties (about 95 % for a normal distribution)

@dataclass
class Result:
    check: str              # what was checked
    requirement: str        # the requirement, in words, with its limits
    measured: float
    unit: str
    u: float                # the standard uncertainty of `measured`, in `unit` (0: none stated)
    lo: float | None        # the lower limit (None: none)
    hi: float | None        # the upper limit
    verdict: str            # "pass", "fail" or "inconclusive"
    margin: float           # how far inside the nearest limit, less the expanded uncertainty: above 0 is room to spare
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

def judge(check: str, requirement: str, measured: float, unit: str, u: float = 0.0, lo: float | None = None,
          hi: float | None = None, detail: str = "") -> Result:
    """Decide `measured` against the limits `lo` and `hi` (either may be None, not both) with the uncertainty `u` (standard).
    The rule is the simple acceptance one with guard bands: it passes when the whole interval of measured +- K * u is inside
    the limits, fails when the whole interval is outside, and is inconclusive when the limit lies within it: a measurement
    this uncertain can't say. A value that is not a number fails"""
    if lo is None and hi is None:
        raise ValueError("a requirement has a limit: give lo, hi or both")
    if lo is not None and hi is not None and lo > hi:
        raise ValueError(f"the lower limit {lo:g} is above the upper {hi:g}")
    if not u >= 0:
        raise ValueError("an uncertainty is 0 or more")
    measured = float(measured)
    if not math.isfinite(measured):
        return Result(check, requirement, measured, unit, float(u), lo, hi, "fail", float("-inf"), detail or "not a finite number")
    room = min(([measured - lo] if lo is not None else []) + ([hi - measured] if hi is not None else []))
    margin = room - K * u
    verdict = "pass" if margin >= 0 else "fail" if room <= -K * u else "inconclusive"
    return Result(check, requirement, measured, unit, float(u), lo, hi, verdict, float(margin), detail)

def overall(results) -> str:
    """"fail" when any result fails, else "inconclusive" when any is, else "pass" ("inconclusive" for none: nothing was shown)"""
    verdicts = {r.verdict for r in results}
    if "fail" in verdicts:
        return "fail"
    if "inconclusive" in verdicts or not verdicts:
        return "inconclusive"
    return "pass"
