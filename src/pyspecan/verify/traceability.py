"""What a radio says about its own state when a verification is made: its reference and synthesizers locked, how old its level
calibration is and how far the chip has warmed since, and how much of a loss it can see. Read from pysdrlib's `Device`
(`caps.sensors`, `sensors()`, `get_level_calibration()`, `caps.loss_detection`) with getattr, so a file
or a stream (nothing to ask) gives what it has and the rest is left out, never invented"""
from datetime import datetime, timezone

from .judge import Result, judge


def _date(text) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

def radio(dev, channel: int = 0, now: datetime | None = None, max_age_days: float = 365.0,
          max_drift_c: float = 10.0) -> tuple[dict, list[Result]]:
    """(facts, results) for a pysdrlib device: `facts` goes into a report's meta (what the radio said), `results` are the
    checks it allows: reference locked, LO locked (each 1 or 0, a result only when the radio reports it), the level
    calibration's age (at most `max_age_days`) and the chip's temperature against the one at calibration (within
    `max_drift_c`). A fact the radio doesn't give is left out and its check is not made"""
    now = now or datetime.now(timezone.utc)
    caps = getattr(dev, "caps", None)
    facts: dict = {}
    results: list[Result] = []
    names = tuple(getattr(caps, "sensors", ()) or ())
    try:
        sensed = dict(dev.sensors(channel)) if names else {}
    except Exception as e:   # a radio that can't answer now is a fact, not a crash
        sensed, facts["sensors_error"] = {}, str(e)
    for key in ("clock_source", "temperature"):
        if key in sensed:
            facts[key] = sensed[key]
    for key, what in (("ref_locked", "reference clock locked"), ("lo_locked", "LO synthesizers locked")):
        if key in sensed:
            facts[key] = bool(sensed[key])
            results.append(judge(what, f"{what} (1: yes)", float(bool(sensed[key])), "", 0.0, 1.0, None))
    for key in ("loss_detection", "timed_tx", "tx_rx_latency", "tx_rx_latency_measured"):
        v = getattr(caps, key, None)
        if v is not None:
            facts[key] = v
    try:
        cal = dev.get_level_calibration(channel)
    except Exception:
        cal = None
    if cal:
        facts["calibration"] = {k: cal[k] for k in ("offset_db", "accuracy", "date", "temperature", "holds") if k in cal}
        when = _date(cal.get("date")) if cal.get("date") else None
        if when is not None:
            age = (now - when).total_seconds() / 86400
            results.append(judge("level calibration age", f"the level calibration is at most {max_age_days:g} days old",
                                 age, "days", 0.0, None, max_age_days, f"made {cal['date']}"))
        if cal.get("temperature") is not None and "temperature" in sensed:
            drift = abs(float(sensed["temperature"]) - float(cal["temperature"]))
            results.append(judge("calibration temperature drift", f"the chip is within {max_drift_c:g} deg C of its temperature at calibration",
                                 drift, "deg C", 0.0, None, max_drift_c, f"{cal['temperature']:g} then, {sensed['temperature']:g} now"))
        if cal.get("holds") is False:
            results.append(judge("calibration applies", "the gains and frequency are those of the level calibration (1: yes)",
                                 0.0, "", 0.0, 1.0, None))
    return facts, results
