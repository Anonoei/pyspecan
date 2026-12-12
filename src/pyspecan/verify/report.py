"""A verification report: the results, who and what they are for, and a digest that shows whether it was changed afterwards

The report says what was checked, against which requirement, with what uncertainty, and what the reference equipment was
(the notes you give: certificate numbers, calibration dates). It carries a SHA-256 digest of its content: it shows a change,
it is not a signature, and it proves nothing about who made it. It is a self-verification record: not an accreditation, and
not a statement of compliance with a standard, which only an accredited laboratory can give."""
import hashlib
import html
import json
import platform
from datetime import datetime, timezone
from importlib import metadata

from .judge import K, Result, overall

FORMAT = "pyspecan-verification"
VERSION = 1
NOTICE = ("A self-verification record. The requirements are the ones entered with it and the reference equipment is as stated "
          "in it. It is not an accreditation or a certificate, and it does not state compliance with CISPR 16-1-1 or any "
          "standard: that is the work of an accredited laboratory with traceable calibrations.")

def environment() -> dict:
    """What produced the report: the versions of pyspecan, numpy and python"""
    import numpy
    try:
        version = metadata.version("pyspecan")
    except metadata.PackageNotFoundError:
        version = "unknown"
    return {"pyspecan": version, "numpy": numpy.__version__, "python": platform.python_version()}

def digest(body: dict) -> str:
    """The SHA-256 of the report's content (everything but the digest), as canonical json"""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=True).encode()).hexdigest()

def build(results: list[Result], meta: dict | None = None, when: datetime | None = None) -> dict:
    """The report as a dict: `meta` is what you say about the setup (the instrument, its serial, the operator, the reference
    equipment and its certificates, the temperature...), and it is kept as given"""
    body = {"format": FORMAT, "version": VERSION, "date": (when or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%SZ"),
            "environment": environment(), "meta": dict(meta or {}), "coverage_factor": K,
            "overall": overall(results), "results": [r.to_dict() for r in results], "notice": NOTICE}
    return {**body, "sha256": digest(body)}

def dumps(report: dict) -> str:
    return json.dumps(report, indent=1, sort_keys=True)

def loads(text: str) -> dict:
    """The report in `text`, ValueError if it is not one or its digest does not match its content"""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"the report is not valid json: {e}") from None
    if not isinstance(d, dict) or d.get("format") != FORMAT:
        raise ValueError("not a pyspecan verification report")
    if d.get("version") != VERSION:
        raise ValueError(f"report version {d.get('version')!r}: this pyspecan reads version {VERSION}")
    body = {k: v for k, v in d.items() if k != "sha256"}
    if d.get("sha256") != digest(body):
        raise ValueError("the digest does not match: the report was changed after it was made")
    return d

def _num(v, unit: str = "") -> str:
    return "" if v is None else f"{v:.4g}" + (f" {unit}" if unit else "")

def _limits(r: dict) -> str:
    return f"{_num(r['lo'])} to {_num(r['hi'])}" if r["lo"] is not None and r["hi"] is not None else (
        f">= {_num(r['lo'])}" if r["lo"] is not None else f"<= {_num(r['hi'])}")

def text(report: dict) -> str:
    """The report as plain text"""
    out = [f"Verification report, {report['date']}: {report['overall'].upper()}", ""]
    out += [f"{k}: {v}" for k, v in report["meta"].items()]
    env = report["environment"]
    out += ["", f"pyspecan {env['pyspecan']}, numpy {env['numpy']}, python {env['python']}", ""]
    for r in report["results"]:
        out.append(f"{r['verdict'].upper():12} {r['check']}: {r['requirement']}")
        out.append(f"{'':12} measured {_num(r['measured'], r['unit'])} (u {_num(r['u'])}, k={report['coverage_factor']:g}), "
                   f"limits {_limits(r)}, margin {_num(r['margin'])}" + (f"; {r['detail']}" if r["detail"] else ""))
    n = {v: sum(r["verdict"] == v for r in report["results"]) for v in ("pass", "fail", "inconclusive")}
    out += ["", f"{n['pass']} pass, {n['fail']} fail, {n['inconclusive']} inconclusive", "", NOTICE, f"sha256 {report['sha256']}"]
    return "\n".join(out) + "\n"

STYLE = ("body{font:14px/1.45 system-ui,sans-serif;max-width:900px;margin:2em auto;padding:0 1em;color:#1b1f23}"
         "table{border-collapse:collapse;width:100%}td,th{padding:.25em .6em .25em 0;text-align:left;vertical-align:top;"
         "border-bottom:1px solid #ddd}th{color:#555}.pass{color:#1b7f3b;font-weight:600}.fail{color:#b00020;font-weight:600}"
         ".inconclusive{color:#9a6700;font-weight:600}.note{color:#555}code{font-size:12px}@media print{body{margin:0}}")

def html_page(report: dict) -> str:
    """The report as one html page that needs nothing to open or print"""
    e = html.escape
    rows = "".join(
        f"<tr><td class={r['verdict']}>{e(r['verdict'])}</td><td>{e(r['check'])}<div class=note>{e(r['requirement'])}</div></td>"
        f"<td>{e(_num(r['measured'], r['unit']))}<div class=note>u {e(_num(r['u']))}</div></td><td>{e(_limits(r))}</td>"
        f"<td>{e(_num(r['margin']))}</td><td class=note>{e(r['detail'])}</td></tr>" for r in report["results"])
    meta = "".join(f"<tr><th>{e(str(k))}</th><td>{e(str(v))}</td></tr>" for k, v in report["meta"].items())
    env = report["environment"]
    return (f"<!DOCTYPE html><html><head><meta charset=utf-8><title>Verification report</title><style>{STYLE}</style></head><body>"
            f"<h1>Verification report: <span class={report['overall']}>{e(report['overall'])}</span></h1>"
            f"<p class=note>{e(report['date'])}, pyspecan {e(env['pyspecan'])}, numpy {e(env['numpy'])}, python {e(env['python'])}</p>"
            f"<table>{meta}</table><h2>Results</h2><table><tr><th>Verdict<th>Check<th>Measured<th>Limits<th>Margin<th>Detail</tr>{rows}</table>"
            f"<p class=note>Uncertainties are standard (k = 1); a result passes when the measurement plus or minus "
            f"{report['coverage_factor']:g} of them is inside its limits. The margin is the room left inside the nearest limit after that.</p>"
            f"<p>{e(NOTICE)}</p><p class=note><code>sha256 {e(report['sha256'])}</code></p></body></html>")
