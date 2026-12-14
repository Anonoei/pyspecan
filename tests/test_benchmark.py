"""tools/benchmark.py: every plot timed against a PSD on the same blocks"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def test_benchmark_writes_costs_in_psds(tmp_path):
    out = tmp_path / "benchmark.json"
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "benchmark.py"), "--plots", "scope,spectrogram",
                           "--blocks", "3", "--warmup", "1", "--sweep", "10", "--markers", "--json", str(out)],
                          capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, proc.stderr
    assert "PSD reference" in proc.stdout and "x PSD" in proc.stdout and "declared" in proc.stdout and "Marker" in proc.stdout
    d = json.loads(out.read_text())
    assert d["bench"] == "plots" and d["meta"]["args"]["block"] == 10000
    r = d["results"]
    assert {"PSD ms", "Scope x PSD", "Spectrogram x PSD", "marker peak"} <= set(r) # the reference always runs
    assert all(r[k]["value"] > 0 for k in ("PSD ms", "Scope x PSD", "Spectrogram x PSD"))

def test_benchmark_times_the_dsp_plots_with_their_search_and_background_run(tmp_path):
    import pytest

    from pyspecan.plots.settings import HAVE_RPPS
    if not HAVE_RPPS:
        pytest.skip("needs rpps (pyspecan[dsp])")
    out = tmp_path / "dsp.json"
    proc = subprocess.run([sys.executable, str(ROOT / "tools" / "benchmark.py"), "--plots", "constellation,signal profile",
                           "--blocks", "3", "--warmup", "2", "--sweep", "10", "--json", str(out)],
                          capture_output=True, text=True, timeout=600, check=False)
    assert proc.returncode == 0, proc.stderr
    d = json.loads(out.read_text())
    assert all(d["results"][f"{name} x PSD"]["value"] for name in ("Constellation", "Signal Profile")), proc.stdout
