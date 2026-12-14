"""`python -m pyspecan selftest | evaluate | check`: run the self-checks, judge readings, check a report's digest (see the package docstring)"""
import argparse
import json
import pathlib
import sys

from pysdrlib.err import Error as PysdrlibError

from . import CHECKS, references, report, selftest, traceability


def _write(path: str | None, content: str) -> None:
    if path:
        pathlib.Path(path).write_text(content, encoding="utf-8")

def _emit(args, results, meta) -> int:
    rep = report.build(results, meta)
    _write(args.json, report.dumps(rep))
    _write(args.html, report.html_page(rep))
    _write(args.text, report.text(rep))
    sys.stdout.write(report.text(rep))
    return 0 if rep["overall"] == "pass" else 1

def with_radio(args, results, meta):
    """`results` and `meta` with what the radio named by --radio says of itself (opened for the check, closed after)"""
    if not args.radio:
        return results, meta
    import pysdrlib
    dev = pysdrlib.open(args.radio, serial=args.serial) if args.serial else pysdrlib.open(args.radio)
    try:
        facts, extra = traceability.radio(dev, max_age_days=args.max_age_days)
    finally:
        dev.close()
    return list(results) + extra, {**meta, "radio": {"name": args.radio, **facts}}

def evaluate(spec: dict):
    """(results, meta) of a readings file's content"""
    if not isinstance(spec, dict) or not isinstance(spec.get("checks"), list):
        raise ValueError('a readings file is {"meta": {...}, "checks": [{"check": name, "args": {...}}, ...]}')
    results = []
    for i, item in enumerate(spec["checks"]):
        name = item.get("check") if isinstance(item, dict) else None
        if name not in CHECKS:
            raise ValueError(f"check {i + 1}: {name!r} is not one of {', '.join(CHECKS)}")
        try:
            got = CHECKS[name](**item.get("args", {}))
            results.extend(got if isinstance(got, list) else [got])
        except (TypeError, ValueError) as e:
            raise ValueError(f"check {i + 1} ({name}): {e}") from None
    return results, spec.get("meta", {})

def parser() -> argparse.ArgumentParser:
    """The verification commands' parser: selftest, evaluate, check"""
    ap = argparse.ArgumentParser(prog="python -m pyspecan", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, helptext in (("selftest", "check pyspecan's own measurement math"), ("evaluate", "judge readings from a file")):
        p = sub.add_parser(name, help=helptext)
        if name == "evaluate":
            p.add_argument("readings")
        else:
            p.add_argument("--pulse-response", action="store_true", help="also compare the quasi-peak weighting with CISPR 16-1-1's pulse response")
            p.add_argument("--reference", help="a json pulse response table to compare with instead of the built in transcription (implies --pulse-response)")
        p.add_argument("--radio", help="also check a radio's own state: reference and LO locked, the age of its level calibration and its temperature since (a pysdrlib device name)")
        p.add_argument("--serial", help="the serial of the radio, when there are several")
        p.add_argument("--max-age-days", type=float, default=365.0, help="the oldest a level calibration may be [days]")
        for k in ("json", "html", "text"):
            p.add_argument(f"--{k}", help=f"also write the report as {k} to this path")
    sub.add_parser("check", help="verify a json report's digest").add_argument("report")
    return ap

def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.cmd == "selftest":
            return _emit(args, *with_radio(args, selftest.run(args.pulse_response or bool(args.reference), references.load(args.reference) if args.reference else None), {"what": "pyspecan self-checks"}))
        if args.cmd == "evaluate":
            return _emit(args, *with_radio(args, *evaluate(json.loads(pathlib.Path(args.readings).read_text(encoding="utf-8")))))
        rep = report.loads(pathlib.Path(args.report).read_text(encoding="utf-8"))
        print(f"digest matches: {rep['overall']}, {len(rep['results'])} results, {rep['date']}")
        return 0
    except (OSError, ValueError, PysdrlibError) as e: # (no such radio is an error, not a failed check)
        print(f"error: {e}", file=sys.stderr)
        return 2
