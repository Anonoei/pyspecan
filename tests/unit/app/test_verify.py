"""The verification toolkit: the decision rule, the checks on readings, the self-checks and the report's digest"""
import json

import numpy as np
import pytest

from pyspecan.verify import CHECKS, K, checks, judge, overall, report, selftest
from pyspecan.verify.cli import evaluate, main


def test_judge_passes_fails_and_is_inconclusive_by_the_uncertainty():
    assert judge("x", "r", 0.5, "dB", 0.1, -1, 1).verdict == "pass"
    assert judge("x", "r", 0.9, "dB", 0.1, -1, 1).verdict == "inconclusive"   # 0.9 + 2 * 0.1 is over the limit
    assert judge("x", "r", 1.5, "dB", 0.1, -1, 1).verdict == "fail"
    assert judge("x", "r", 1.1, "dB", 0.1, -1, 1).verdict == "inconclusive"   # over the limit, but within K * u of it
    assert judge("x", "r", 0.0, "dB", 0.0, hi=1).margin == pytest.approx(1.0) and judge("x", "r", 0.0, "dB", 0.25, hi=1).margin == pytest.approx(1.0 - K * 0.25)
    assert judge("x", "r", float("nan"), "dB", 0, -1, 1).verdict == "fail"
    for bad in ({}, {"lo": 2, "hi": 1}, {"hi": 1, "u": -1}):
        with pytest.raises(ValueError):
            judge("x", "r", 0.0, "dB", **({"u": 0.0} | bad))
    assert overall([]) == "inconclusive"
    assert overall([judge("x", "r", 0, "dB", 0, -1, 1)]) == "pass"

def test_level_and_frequency_checks_carry_the_sources_uncertainty():
    assert checks.level_accuracy(-29.8, -30.0, 0.5, applied_u_db=0.1).verdict == "pass"
    assert checks.level_accuracy(-29.55, -30.0, 0.5, applied_u_db=0.2).verdict == "inconclusive"   # the source can't tell
    assert checks.level_accuracy(-29.0, -30.0, 0.5).verdict == "fail"
    f = checks.frequency_accuracy(1e9 + 3.0, 1e9, 5.0, applied_ppm=0.5, sigma_hz=1.0)
    assert f.measured == pytest.approx(0.003) and f.u == pytest.approx(np.hypot(0.5, 0.001)) and f.verdict == "pass"
    with pytest.raises(ValueError):
        checks.frequency_accuracy(1.0, 0.0, 1.0)

def test_linearity_finds_the_worst_point_and_the_compression():
    applied = np.arange(-60.0, 1.0, 10.0)
    ok = checks.level_linearity(applied, applied + 0.05, 0.3)
    assert ok.verdict == "pass" and "no 1 dB compression" in ok.detail
    squashed = applied.copy()
    squashed[-1] -= 1.5
    r = checks.level_linearity(applied, squashed, 0.5)
    assert r.verdict == "fail" and r.measured == pytest.approx(-1.5) and "1 dB compression at 0" in r.detail
    with pytest.raises(ValueError):
        checks.level_linearity(applied, applied[:-1], 0.5)

def test_bandwidth_is_read_where_the_response_falls():
    f = np.linspace(-10e3, 10e3, 401)
    y = -6.0 * (2 * f / 9e3) ** 2    # the CISPR band B Gaussian: 6 dB down at +-4.5 kHz
    r = checks.bandwidth(f, y, 9e3, tol=0.05)
    assert r.measured == pytest.approx(9e3, rel=0.01) and r.verdict == "pass"
    assert checks.bandwidth(f, y, 12e3, tol=0.05).verdict == "fail"
    with pytest.raises(ValueError):
        checks.bandwidth(f, np.zeros_like(f), 9e3)   # never falls

def test_flatness_noise_floor_pulse_response_and_limit():
    assert checks.flatness([1, 2, 3], [0.1, -0.2, 0.0], 0.5).verdict == "pass"
    assert checks.flatness([1, 2, 3], [1.0, -1.0, 0.0], 0.5).verdict == "fail"
    n = checks.noise_floor([-110.0, -111.0, -109.0, -110.0], -100.0)
    assert n.verdict == "pass" and n.measured == pytest.approx(-110.0)
    prf = [100.0, 25.0, 10.0]
    reference = [0.0, -4.0, -7.0]
    assert checks.pulse_response(prf, [-10.0, -14.5, -17.0], reference, 1.0).verdict == "pass"
    assert checks.pulse_response(prf, [-10.0, -16.5, -17.0], reference, 1.0).verdict == "fail"
    assert checks.limit("second harmonic", -45.0, "dBc", hi=-40.0).verdict == "pass"
    for call in (lambda: checks.pulse_response(prf, [0, 0], reference, 1.0), lambda: checks.noise_floor([], -1.0)):
        with pytest.raises(ValueError):
            call()

def test_the_self_checks_pass_on_pyspecans_own_math():
    results = selftest.run()
    assert len(results) >= 20 and overall(results) == "pass", [r.check for r in results if r.verdict != "pass"]

def test_the_report_round_trips_and_shows_a_change():
    rep = report.build([checks.level_accuracy(-29.9, -30.0, 0.5), checks.limit("harmonic", -30.0, "dBc", hi=-40.0)],
                       {"operator": "<b>A</b>", "reference": "generator cal 2026-01-02"})
    assert rep["overall"] == "fail" and "not an accreditation" in rep["notice"]
    text = report.dumps(rep)
    assert report.loads(text)["sha256"] == rep["sha256"]
    tampered = json.loads(text)
    tampered["results"][1]["verdict"] = "pass"
    with pytest.raises(ValueError, match="digest"):
        report.loads(json.dumps(tampered))
    with pytest.raises(ValueError):
        report.loads('{"format": "other"}')
    page = report.html_page(rep)
    assert "&lt;b&gt;A&lt;/b&gt;" in page and "<b>A</b>" not in page and "sha256" in page
    assert "FAIL" in report.text(rep) and rep["sha256"] in report.text(rep)

def test_the_command_line_evaluates_readings_and_checks_a_digest(tmp_path, capsys):
    spec = {"meta": {"instrument": "test"}, "checks": [
        {"check": "level_accuracy", "args": {"measured_db": -30.1, "applied_db": -30.0, "tol_db": 0.5}}]}
    src = tmp_path / "readings.json"
    src.write_text(json.dumps(spec))
    out = tmp_path / "r.json"
    assert main(["evaluate", str(src), "--json", str(out), "--html", str(tmp_path / "r.html"), "--text", str(tmp_path / "r.txt")]) == 0
    assert (tmp_path / "r.html").read_text().startswith("<!DOCTYPE html>") and "PASS" in (tmp_path / "r.txt").read_text()
    assert main(["check", str(out)]) == 0
    out.write_text(out.read_text().replace('"pass"', '"fail"', 1))
    assert main(["check", str(out)]) == 2 and "digest" in capsys.readouterr().err
    for bad in ({"checks": [{"check": "nope"}]}, {"checks": [{"check": "level_accuracy", "args": {"x": 1}}]}, {"meta": {}}):
        with pytest.raises(ValueError):
            evaluate(bad)
    assert set(CHECKS) >= {"level_accuracy", "pulse_response", "limit"}


def test_the_quasi_peak_pulse_response_is_compared_with_the_standards_table():
    from pyspecan.verify import references
    assert set(references.CISPR_QP_PULSE) == {"A", "B", "C/D"} and "secondary source" in references.SOURCE
    for ref in references.CISPR_QP_PULSE.values():
        rates = [p for p, _, _ in ref.points]
        assert rates == sorted(rates, reverse=True) and all(tol > 0 for _, _, tol in ref.points)
    a = selftest.pulse_response(bands=("A",), rates=(100.0, 10.0))
    assert [r.verdict for r in a] == ["pass", "pass"] and "0.005 s" in a[0].detail    # band A at the width of a pulse through its filter
    coarse = selftest.pulse_response(dt=1e-2, bands=("A",), rates=(100.0,))
    assert coarse[0].detail != a[0].detail   # a frame that is not the pulse's width reads differently: the detail says which
    with pytest.raises(KeyError):
        selftest.pulse_response(bands=("E",))


def test_a_poi_claim_needs_the_analysis_the_speed_and_a_source_that_sees_its_losses():
    base = dict(fs=1e6, nfft=1024, overlap=0.75, win="blackman", tol_db=1.0)
    ok = checks.poi_claim(1e-3, frame_time_s=100e-6, lost_samples=0, loss_detection="complete", **base)
    assert [r.verdict for r in ok] == ["pass", "pass", "pass"]
    assert checks.poi_claim(1e-4, frame_time_s=100e-6, lost_samples=0, loss_detection="complete", **base)[0].verdict == "fail"   # too short a burst
    assert checks.poi_claim(1e-3, frame_time_s=300e-6, lost_samples=0, loss_detection="complete", **base)[1].verdict == "fail"   # slower than the frames
    assert checks.poi_claim(1e-3, frame_time_s=100e-6, lost_samples=5, loss_detection="complete", **base)[2].verdict == "fail"
    blind = checks.poi_claim(1e-3, frame_time_s=100e-6, lost_samples=0, loss_detection="partial", **base)[2]
    assert blind.verdict == "inconclusive" and "partial" in blind.detail    # nothing lost that it could see: not the same as nothing lost
    unknown = checks.poi_claim(1e-3, **base)
    assert [r.verdict for r in unknown] == ["pass", "inconclusive", "inconclusive"]
    rep = report.build(unknown)
    assert report.loads(report.dumps(rep))["overall"] == "inconclusive"
    results, _ = evaluate({"checks": [{"check": "poi_claim", "args": {"required_s": 1e-3, **base}}]})
    assert len(results) == 3


def test_a_pulse_response_table_you_hold_replaces_the_transcription(tmp_path, capsys):
    import json as j

    from pyspecan.verify import references
    path = tmp_path / "table.json"
    path.write_text(j.dumps({"A": {"ref_prf": 25, "points": [[100, -3.5, 0.2], [10, 4.4, 0.2]]}}))
    table = references.load(path)
    got = selftest.pulse_response(reference=table)
    assert [r.requirement.split()[2] for r in got] == ["100", "10"] and "--reference" in got[0].detail
    assert all(r.verdict == "pass" for r in selftest.pulse_response(reference=table, rates=(100.0,)))
    for bad in ('{"A": {"ref_prf": 25}}', '{"A": {"ref_prf": 25, "points": [[100, -4, 0]]}}', "[]", "{"):
        path.write_text(bad)
        with pytest.raises(ValueError):
            references.load(path)
    path.write_text(j.dumps({"A": {"ref_prf": 25, "points": [[100, -3.5, 0.2]]}}))
    assert main(["selftest", "--reference", str(path)]) in (0, 1) and "band A quasi-peak pulse response" in capsys.readouterr().out


def test_python_dash_m_pyspecan_runs_the_verification_commands(monkeypatch, tmp_path, capsys):
    from pyspecan._internal.main import main as specan_main
    out = tmp_path / "r.json"
    monkeypatch.setattr("sys.argv", ["pyspecan", "selftest", "--json", str(out)])
    with pytest.raises(SystemExit) as e:
        specan_main()
    assert e.value.code == 0 and "PASS" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["pyspecan", "check", str(out)])
    with pytest.raises(SystemExit) as e:
        specan_main()
    assert e.value.code == 0


class _Caps:
    sensors = ("ref_locked", "lo_locked", "temperature", "clock_source")
    loss_detection = "complete"
    timed_tx = True
    tx_rx_latency = 1e-6
    tx_rx_latency_measured = False

class _Dev:
    caps = _Caps()
    def __init__(self, temp=40.0, ref=True, cal=None):
        self.temp, self.ref, self.cal = temp, ref, cal
    def sensors(self, channel=0):
        return {"ref_locked": self.ref, "lo_locked": True, "temperature": self.temp, "clock_source": "internal"}
    def get_level_calibration(self, channel=0):
        return self.cal

def test_traceability_radio():
    from datetime import datetime, timezone

    from pyspecan.verify import traceability
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    cal = {"offset_db": -3.0, "accuracy": 0.5, "date": "2026-12-01", "temperature": 38.0, "holds": True}
    facts, res = traceability.radio(_Dev(cal=cal), now=now)
    assert facts["loss_detection"] == "complete" and facts["clock_source"] == "internal"
    assert facts["calibration"]["date"] == "2026-12-01"
    assert {r.check: r.verdict for r in res} == {"reference clock locked": "pass", "LO synthesizers locked": "pass",
                                                  "level calibration age": "pass", "calibration temperature drift": "pass"}
    _, res = traceability.radio(_Dev(temp=60.0, ref=False, cal={**cal, "date": "2024-01-01", "holds": False}), now=now)
    bad = {r.check for r in res if r.verdict == "fail"}
    assert bad == {"reference clock locked", "level calibration age", "calibration temperature drift", "calibration applies"}

def test_traceability_without_a_radio():
    from pyspecan.verify import traceability
    assert traceability.radio(object()) == ({}, [])

def test_selftest_with_a_radio_reports_what_the_radio_says_of_itself(tmp_path, monkeypatch, capsys):
    import pysdrlib
    class Dev:
        caps = type("Caps", (), {"sensors": ("ref_locked", "lo_locked", "temperature"), "loss_detection": True})()
        closed = False
        def sensors(self, channel=0):
            return {"ref_locked": True, "lo_locked": True, "temperature": 40.0}
        def get_level_calibration(self, channel=0):
            return None
        def close(self):
            Dev.closed = True
    monkeypatch.setattr(pysdrlib, "open", lambda name, **kw: Dev())
    out = tmp_path / "r.json"
    assert main(["selftest", "--radio", "sim", "--json", str(out)]) == 0
    rep = json.loads(out.read_text())
    assert rep["meta"]["radio"]["name"] == "sim" and rep["meta"]["radio"]["ref_locked"] is True and Dev.closed
    assert any("reference clock locked" in r["check"] for r in rep["results"])
