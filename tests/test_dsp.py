"""The DSP plots on rpps (pyspecan.plots.dsp): signal boxes, selection, constellation, eye diagram, network analyzer.
Skipped without rpps, except the checks that pyspecan works without it"""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from conftest import FakeModel
from pyspecan import settings
from pyspecan.plots import PLOTS, PlotSet, Source
from pyspecan.plots.settings import HAVE_RPPS


def _shipped() -> bool:
    """rpps has its shipped config (RPPS_CONFIG_SHIPPED=0 leaves it out: no profiles, no blind tools' names)"""
    if not HAVE_RPPS:
        return False
    import rpps.profile
    return bool(rpps.profile.ls())

ROOT = Path(__file__).resolve().parent.parent
need_rpps = pytest.mark.skipif(not HAVE_RPPS, reason="needs rpps (pyspecan[dsp])")
need_config = pytest.mark.skipif(not _shipped(), reason="needs rpps' shipped config (RPPS_CONFIG_SHIPPED=0 leaves it out)")

FS = 1e6
BLOCK = 12500

def modulated(points, n, baud, f0, beta=0.35, seed=0, channel=None):
    """n samples of random symbols from `points` through a root raised cosine, at f0 [Hz]"""
    from rpps.signal.filters.shaping import rrc_pulse
    rng = np.random.default_rng(seed)
    sps = FS / baud
    k = int(n / sps) + 40
    s = np.asarray(points)[rng.integers(0, len(points), k)]
    up = np.zeros(int(k * sps) + 1, complex)
    up[(np.arange(k) * sps).astype(int)] = s
    h = rrc_pulse(np.arange(-8 * sps, 8 * sps + 1) / sps, beta)
    x = np.convolve(up, h, "same")[:n]
    if channel is not None:
        x = np.convolve(x, channel)[:n]
    return x * np.exp(2j * np.pi * f0 * np.arange(n) / FS)

QPSK = np.array([1 + 1j, -1 + 1j, -1 - 1j, 1 - 1j]) / np.sqrt(2)

def narrowband(n, f0, bw, power, seed):
    """Noise `bw` wide at `f0`, `power` as mean |x|^2 (a tone rpps does not find)"""
    rng = np.random.default_rng(seed)
    spec = np.fft.fft(rng.standard_normal(n) + 1j * rng.standard_normal(n))
    f = np.fft.fftfreq(n, 1 / FS)
    spec[np.abs(f) > bw / 2] = 0
    x = np.fft.ifft(spec)
    x *= np.sqrt(power / np.mean(np.abs(x) ** 2)) * np.exp(2j * np.pi * f0 * np.arange(n) / FS)
    return x

def capture(sig_points=QPSK, n=BLOCK * 8, baud=50e3, f0=150e3, channel=None, tone=True, seed=0):
    x = modulated(sig_points, n, baud, f0, channel=channel, seed=seed)
    if tone:
        x = x + narrowband(n, -200e3, 20e3, 0.3, seed + 2) # a band: rpps' finder takes a bare tone for a spur, not a signal
    rng = np.random.default_rng(seed + 1)
    return (x + 0.02 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)

def setup(*names, **globals_):
    """A source and a PlotSet-like group of plots sharing their globals"""
    from pyspecan.plots.base import default_globals
    model = FakeModel(fs=FS, nfft=1024)
    src = Source(model)
    g = default_globals(**globals_)
    return model, src, [PLOTS.get(n)(src, globals=g) for n in names]

def run(model, src, plots, sig, blocks=4):
    frames = None
    for i in range(blocks):
        model.samples = sig[i * BLOCK:(i + 1) * BLOCK]
        src.tick()
        frames = [p.update() for p in plots]
    return frames

# --- without rpps --- #
def _py(code: str, env_extra: dict):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), **env_extra)
    return subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120, check=False)

def test_pyspecan_runs_without_rpps(tmp_path):
    layout = tmp_path / "layout.json"
    layout.write_text(json.dumps({"globals": {"cal_db": -3, "dsp_freq": "150k", "dsp_mod": "qpsk"}, "rows": [[{"type": "PSD"}]]}))
    code = f"""
import sys
from pyspecan.plots import PLOTS, MARKER_KINDS, GLOBAL_SETTINGS, layout
assert "Constellation" not in PLOTS and "signals" not in MARKER_KINDS, PLOTS.names()
assert not any(g.key.startswith("dsp_") for g in GLOBAL_SETTINGS)
spec = layout.load({str(layout)!r}) # saved where rpps was installed: its analysis globals have nothing to set
layout.validate(spec)
assert spec.globals == {{"cal_db": -3}}, spec.globals
try:
    layout.parse_inline(["Constellation"])
except ValueError as e:
    assert "pyspecan[dsp]" in str(e), e
else:
    sys.exit("a DSP plot was accepted")
assert "rpps" not in sys.modules
print("ok")
"""
    out = _py(code, {"PYSPECAN_NO_RPPS": "1"})
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr

def test_importing_pyspecan_does_not_import_rpps():
    out = _py("import sys, pyspecan.plots; print('rpps' in sys.modules)", {})
    assert out.returncode == 0 and out.stdout.strip() == "False", out.stderr

# --- signals and the selection --- #
@need_rpps
def test_signals_marker_boxes_every_signal_and_marks_the_analysed_one():
    model, src, (psd,) = setup("PSD")
    psd.markers.add("signals")
    (f,) = run(model, src, [psd], capture())
    bands = {b.label: b for b in f.axes[0].bands}
    assert set(bands) == {"S1", "S2"} # numbered by survey id
    tone, qpsk = sorted(bands.values(), key=lambda b: b.lo)
    assert tone.lo < -200e3 < tone.hi and qpsk.lo < 150e3 < qpsk.hi and 50e3 < qpsk.hi - qpsk.lo < 75e3
    assert qpsk.color == "#5cb85c" and tone.color != qpsk.color # the strongest (widest power) is analysed
    assert all(b.owner == "" and b.edit == ("dsp_freq", "dsp_bw") for b in bands.values()) # a click sets the globals
    assert qpsk.ylo < qpsk.yhi and qpsk.yhi > f.axes[0].ymin # a box from the floor to the peak
    tr = f.axes[0].traces[-1] # the marker trace as drawn (vbw smoothed): each box tops out just over it
    x, y = np.asarray(tr.x), np.asarray(tr.y)
    for b in bands.values():
        top = y[(x >= b.lo) & (x <= b.hi)].max()
        assert top < b.yhi <= top + 1.5, (b.label, b.yhi, top)
    text = [" ".join(r.cells) for r in f.table.rows]
    assert any(qpsk.label in t and "analysed" in t and "SNR" in t for t in text), text

@need_rpps
def test_a_click_on_a_box_selects_it_for_every_plot():
    from pyspecan.plots.drag import commit, hit_test
    model = FakeModel(fs=FS, nfft=1024)
    src = Source(model)
    plots = PlotSet(src)
    psd_id = plots.add("PSD")
    con_id = plots.add("Constellation")
    psd, con = plots.get(psd_id), plots.get(con_id)
    psd.markers.add("signals")
    run(model, src, [psd, con], capture())
    tone = min(psd.update().axes[0].bands, key=lambda b: b.lo)
    d = hit_test(psd.update().axes[0], 0, lambda x: x / 100, (tone.lo + tone.hi) / 200) # 100 Hz a pixel: its body
    op, owner, params = commit("off", d, False) # a plain click, nothing moved
    assert (op, owner, set(params)) == ("plot", "", {"dsp_freq", "dsp_bw"})
    for k, v in params.items():
        plots.set(psd_id, k, v)
    assert con.dsp_freq == params["dsp_freq"] # global: the constellation follows
    f = con.update()
    picked = dict(f.readout)["Signal"]
    assert abs(float(picked.split()[0]) + 200) < 2 and "(auto)" not in picked # the tone now (kHz), set by hand

@need_rpps
def test_selection_by_hand_and_the_strongest_is_sticky():
    from pyspecan.plots.dsp.analyzer import analyzer
    model, src, _ = setup()
    sig = capture()
    model.samples = sig[:BLOCK]
    src.tick()
    an = analyzer(src)
    auto = an.selection()
    assert auto.auto and abs(auto.freq - 150e3) < 5e3
    near = an.selection("-190k")
    assert not near.auto and abs(near.freq + 200e3) < 2e3 # the found signal nearest it
    box = an.selection("100k", "20k")
    assert (box.freq, box.width) == (100e3, 20e3) # exactly what was asked
    model.samples = sig[BLOCK:2 * BLOCK]
    src.tick()
    assert an.selection() is auto # the same signal found again: the same channel

# --- symbols --- #
@need_rpps
@pytest.mark.parametrize("mod, points", [
    ("qpsk", QPSK),
    ("8psk", np.exp(2j * np.pi * np.arange(8) / 8)),
    ("16QAM", (np.add.outer(np.arange(-3, 4, 2), 1j * np.arange(-3, 4, 2)).ravel()) / np.sqrt(10)),
])
def test_constellation_finds_the_modulation_and_rate(mod, points):
    model, src, (con,) = setup("Constellation")
    (f,) = run(model, src, [con], capture(points, baud=40e3, tone=False, seed=3))
    r = dict(f.readout)
    assert r["Mod"] == mod and r["Baud"] == "40 kBd", r
    assert float(r["EVM"].rstrip("%")) < 2.5, r # the rate tracked over the history: no timing drift
    syms, ideal = f.axes[0].traces
    assert len(ideal.y) == len(points) and len(syms.y) >= 500
    assert f.axes[0].square and f.axes[0].traces[0].kind == "scatter"

@need_rpps
def test_a_lock_is_followed_and_found_again_when_the_modulation_changes(monkeypatch):
    from pyspecan.plots.dsp import analyzer as an_mod
    monkeypatch.setattr(settings.dsp_analyzer, "RECHECK_S", 0.0) # every block: the test does not wait a second
    model, src, (con,) = setup("Constellation")
    qpsk = capture(QPSK, baud=40e3, tone=False, seed=3)
    psk8 = capture(np.exp(2j * np.pi * np.arange(8) / 8), baud=40e3, tone=False, seed=4)
    (f,) = run(model, src, [con], qpsk)
    assert dict(f.readout)["Mod"] == "qpsk"
    assert an_mod.analyzer(src).following == 1
    (f,) = run(model, src, [con], qpsk[4 * BLOCK:], blocks=2)
    assert dict(f.readout)["Mod"] == "qpsk" # followed, not searched again
    mods = [dict(run(model, src, [con], psk8[i * BLOCK:], blocks=1)[0].readout).get("Mod") for i in range(4)]
    assert mods[-1] == "8psk", mods # the lock went stale and the search found the new one

@need_rpps
def test_followed_locks_are_bounded_and_dropped_on_reset(monkeypatch):
    from pyspecan.plots.dsp import analyzer as an_mod
    model, src, (con,) = setup("Constellation")
    run(model, src, [con], capture(QPSK, baud=40e3, tone=False, seed=3))
    an = an_mod.analyzer(src)
    assert an is an_mod.analyzer(src) and src.analyzer is an
    assert an.following
    src.reset()
    an.selection() # the first ask after a reset
    assert not an.following # nothing carries over a reset
    monkeypatch.setattr(settings.dsp_analyzer, "KEEP_LOCKS", 1)
    run(model, src, [con], capture(QPSK, baud=40e3, tone=False, seed=3))
    run(model, src, [con], capture(QPSK, baud=40e3, tone=False, seed=3), blocks=1)
    assert an.following <= 1

@need_rpps
def test_given_modulation_and_rate_are_used():
    model, src, (con,) = setup("Constellation", dsp_mod="bpsk", dsp_baud="50k")
    (f,) = run(model, src, [con], capture(tone=False))
    r = dict(f.readout)
    assert r["Mod"] == "bpsk" and r["Baud"] == "50 kBd" # what was asked, even if it fits badly
    assert float(r["EVM"].rstrip("%")) > 20.0

@need_rpps
def test_eye_diagram_opens_at_the_symbol_instants():
    model, src, (eye,) = setup("Eye Diagram", decay=0.0)
    (f,) = run(model, src, [eye], capture(tone=False))
    i_axis, q_axis = f.axes
    img = i_axis.image.data.astype(float)
    rows, cols = img.shape
    assert (rows, cols) == (96, 128) and q_axis.image is not None and (i_axis.xmin, i_axis.xmax) == (0.0, 2.0)
    zero = slice(rows // 2 - 3, rows // 2 + 3) # around 0 amplitude
    centre, crossing = cols // 2, cols // 4 # the instants at 0, 1, 2 symbols, the transitions half way between
    assert img[zero, crossing - 2:crossing + 3].sum() > 0
    assert img[zero, centre - 2:centre + 3].sum() < 0.05 * img[zero, crossing - 2:crossing + 3].sum() # open at the instant
    level = round((1 - (1 / np.sqrt(2)) / i_axis.ymax) * (rows - 1) / 2) # +0.707 at the instant
    assert img[level - 3:level + 4, centre].max() >= 0.98 * img[:, centre].max() # (the two levels tie)

@need_rpps
def test_nothing_to_lock_says_why():
    model, src, (con, eye, na) = setup("Constellation", "Eye Diagram", "Network Analyzer")
    rng = np.random.default_rng(0)
    noise = (0.01 * (rng.standard_normal(BLOCK * 2) + 1j * rng.standard_normal(BLOCK * 2))).astype(np.complex64)
    for f in run(model, src, [con, eye, na], noise, blocks=2):
        why = dict(f.readout).get("Lock", "")
        assert why == "no signal found" or "no symbol rate" in why, f.readout

@need_rpps
@pytest.mark.filterwarnings("error") # no 0/0 on silence
def test_silence_chosen_by_hand_says_why_and_raises_nothing():
    model, src, plots = setup("Constellation", "Cyclic Spectrum", dsp_freq="150k", dsp_bw="60k")
    con, cyc = run(model, src, plots, np.zeros(BLOCK * 4, np.complex64))
    assert "no signal" in dict(con.readout)["Lock"] or "too few" in dict(con.readout)["Lock"], con.readout
    assert cyc is not None

@need_rpps
def test_a_carrier_is_not_locked_to():
    model, src, (con,) = setup("Constellation", dsp_freq="-200k", dsp_bw="20k")
    (f,) = run(model, src, [con], capture())
    assert "no symbol rate" in dict(f.readout)["Lock"] and not f.axes[0].traces, f.readout

# --- network analyzer --- #
@need_rpps
def test_network_analyzer_measures_a_two_path_channel():
    echo, delay = 0.3, 4 # an echo 4 samples (4 us) later, 10 dB down
    model, src, (na,) = setup("Network Analyzer", decay=0.9)
    (f,) = run(model, src, [na], capture(tone=False, baud=100e3, channel=np.r_[1.0, np.zeros(delay - 1), echo]), blocks=8)
    mag = f.axes[0].traces[0]
    fb = mag.x # absolute frequencies across the band
    centre = 150e3
    expect = 20 * np.log10(np.abs(1 + echo * np.exp(-2j * np.pi * (fb - centre) * delay / FS)))
    expect -= np.mean(expect[np.abs(fb - centre) <= 100e3 / 4])
    inner = np.abs(fb - centre) <= 0.45 * 100e3 # away from the band edges, where there is little power
    assert np.max(np.abs(mag.y[inner] - expect[inner])) < 0.6, (mag.y[inner], expect[inner])
    ripple = float(dict(f.readout)["Ripple"].split()[0])
    assert abs(ripple - np.ptp(expect)) < 0.6, (ripple, np.ptp(expect))

@need_rpps
def test_network_analyzer_is_flat_for_a_clean_link():
    model, src, (na,) = setup("Network Analyzer")
    (f,) = run(model, src, [na], capture(tone=False), blocks=6)
    mag, phase, _gd = f.axes
    assert float(dict(f.readout)["Ripple"].split()[0]) < 0.5
    assert np.max(np.abs(phase.traces[0].y)) < 3.0 # degrees
    assert all(a.xfmt == "freq" for a in f.axes) and mag.xmin < 150e3 < mag.xmax

# --- the VSA plots --- #
EIGHT = np.exp(2j * np.pi * np.arange(8) / 8)

@need_rpps
def test_impulse_response_finds_an_echo():
    for taper in ("hann", "blackman"):
        model, src, (ir,) = setup("Impulse Response")
        ir.set("taper", taper)
        (f,) = run(model, src, [ir], capture(tone=False, channel=np.r_[1.0, np.zeros(79), 0.1]), blocks=6) # 80 us, -20 dB
        echo = dict(f.readout)["Echo"]
        assert echo.startswith("-20") or echo.startswith("-19"), f.readout
        assert echo.endswith("80 µs"), f.readout
        assert f.axes[0].xfmt == "time"
    model, src, (ir,) = setup("Impulse Response")
    (f,) = run(model, src, [ir], capture(tone=False), blocks=6)
    assert "Echo" not in dict(f.readout) # a clean link: the taper's sidelobes are not echoes

@need_rpps
def test_error_vector_and_summary():
    model, src, (ev, evs, con) = setup("Error Vector", "Error Vector Spectrum", "Constellation")
    frames = run(model, src, [ev, evs, con], capture(EIGHT, tone=False))
    r = dict(frames[0].readout)
    assert float(r["EVM"].split("%")[0]) < 2.5 and float(r["MER"].split()[0]) > 30
    assert abs(float(r["Gain imb"].split()[0])) < 0.3 and abs(float(r["Quad err"].rstrip("°"))) < 1
    assert [a.ylabel for a in frames[0].axes] == ["EVM (%)", "Mag err (%)", "Phase err (deg)"]
    assert float(dict(frames[1].readout)["Error / signal"].split()[0]) < -30 # a clean signal's error is far down
    assert "MER" in dict(frames[2].readout) # the constellation carries the summary too

@need_rpps
def test_cyclic_spectrum_finds_the_rate_blind():
    model, src, (cs,) = setup("Cyclic Spectrum")
    (f,) = settled(model, src, [cs], capture(tone=False, baud=40e3))
    assert dict(f.readout)["Baud"].startswith("40 kBd")
    assert np.allclose([m.x for m in f.axes[0].markers], [-40e3, 40e3], atol=5) and f.axes[1].image is not None

@need_rpps
def test_symbol_table_and_3d_constellation():
    model, src, (st, c3) = setup("Symbol Table", "3D Constellation")
    st.set("count", 64)
    frames = run(model, src, [st, c3], capture(EIGHT, tone=False))
    table = frames[0].table
    assert table.columns[0] == "Symbol" and len(table.rows) == 8 and all(len(r.cells) == 9 for r in table.rows)
    assert {c for r in table.rows for c in r.cells[1:]} <= set("01234567")
    ax = frames[1].axes[0]
    assert ax.projection == "3d" and [t.name for t in ax.traces] == ["path", "syms"]
    syms = ax.traces[1]
    assert len(syms.x) == 48 and syms.kind == "scatter" and np.allclose(np.abs(syms.y + 1j * syms.z), 1, atol=0.1)

@need_rpps
def test_vector_diagram_and_constellation_density():
    model, src, (vd, cd) = setup("Vector Diagram", "Constellation Density")
    vd.set("count", 100)
    frames = run(model, src, [vd, cd], capture(tone=False))
    ax = frames[0].axes[0]
    path, syms, ideal = ax.traces
    assert (path.kind, syms.kind, len(syms.y), len(ideal.y)) == ("line", "scatter", 100, 4)
    assert len(path.y) > 8 * 90 # the matched filter's path, eight points a symbol
    assert ax.square and np.max(np.abs(path.x + 1j * path.y)) > 1.0 # it swings past the points between symbols
    ax = frames[1].axes[0]
    img = ax.image.data
    assert img.shape == (160, 160) and img.max() == 255 and ax.traces[0].name == "ideal"
    q = img.shape[0] // 2
    assert all(part.max() > 200 for part in (img[:q, :q], img[:q, q:], img[q:, :q], img[q:, q:])) # a cluster per quadrant
    assert img[q - 10:q + 10, q - 10:q + 10].max() == 0 # nothing at the origin

# --- decoding: rpps' profiles through rp.profile.Decoder --- #
def adsb_recording(path, frames=4, seed=1):
    """A SigMF recording of ADS-B squitters at 2 MS/s, 1090 MHz: (its meta path, the payloads)"""
    import rpps as rp
    from pysdrlib import FileSink
    rng = np.random.default_rng(seed)
    tx, s, waves, payloads = rp.profile.load("adsb/mode_s", sps=1).tx(), None, [], [] # a chip a sample: 2 MS/s
    for i in range(frames):
        bits = rng.integers(0, 2, 83).astype(bool)
        payloads.append(np.packbits(bits).tobytes().hex())
        d = rp.Data(bits, Fs=2e6, sps=1, stream=s, flush=i == frames - 1)
        s = d.stream
        waves += [tx(d, fields={"df": 17}).data * 0.5, np.zeros(30000, np.complex64)]
    x = np.concatenate([np.zeros(20000, np.complex64)] + waves + [np.zeros(120000, np.complex64)]) # (blocks of 100k: none cut)
    x = (x + 0.01 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)
    with FileSink(path / "adsb.sigmf", rate=2e6, freq=1090e6) as out:
        out.write(x)
    return path / "adsb.sigmf-meta", payloads

def decoding(meta, **settings):
    from pyspecan.config import Sink
    from pyspecan.controller.base import Controller
    from pyspecan.model.model import GetModel
    class Quiet(Controller):
        def __init__(self, model, **kw):
            super().__init__(model, None, **kw)
        def deliver(self, frames, status):
            pass
    kw = dict(path=str(meta), nfft=1024)
    c = Quiet(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.add_plot("Decode")
    for k, v in settings.items():
        c.set_plot(pid, k, v)
    return c, pid

@need_rpps
@need_config
def test_decode_lists_the_profiles_and_what_the_rate_can_run(tmp_path):
    meta, _ = adsb_recording(tmp_path, frames=1)
    c, pid = decoding(meta)
    c.step()
    f = c.latest[pid]
    fits = {r.cells[0]: r.cells[1] for r in f.table.rows}
    assert fits["adsb/mode_s"] == "yes" and fits["ieee80211b/long"].startswith("needs")
    assert "symbol rate" in fits["dvbs/qpsk"] # its rate is open
    with pytest.raises(ValueError, match="no profile"):
        c.set_plot(pid, "profile", "adsb/nope")

@need_rpps
@need_config
def test_decode_reads_adsb_off_a_recording_newest_first_at_its_time(tmp_path):
    meta, payloads = adsb_recording(tmp_path)
    c, pid = decoding(meta, profile="adsb/mode_s")
    while c.step():
        pass
    f = c.latest[pid]
    r = dict(f.readout)
    assert r["State"] == "locked" and r["Messages"].startswith(f"{len(payloads)} good")
    rows = [row.cells for row in f.table.rows]
    assert [row[4] for row in rows] == payloads[::-1] # every frame, newest first, nothing failed listed
    assert all(row[1] == "frame" and row[2] == "ok" and row[3] == "df=17" for row in rows)
    import datetime as dt
    t0 = c.sink.dev.meta.start_time # the recording's start, plus each frame's place in it
    first = dt.datetime.strptime(rows[-1][0], "%H:%M:%S.%f").time()
    start = dt.datetime.fromtimestamp(t0, dt.timezone.utc)
    assert (dt.datetime.combine(start.date(), first, dt.timezone.utc) - start).total_seconds() == pytest.approx(0.01, abs=2e-3)
    good = f.axes[0].traces[0]
    assert sum(good.y) == len(payloads) # each block's good messages drawn
    c.set_plot(pid, "failed", True) # failed checks listed too, now
    c.command("reset")
    while c.step():
        pass
    assert any(row.cells[2] == "FAIL" for row in c.latest[pid].table.rows)

@need_rpps
@need_config
def test_decode_says_why_it_cannot(tmp_path):
    meta, _ = adsb_recording(tmp_path, frames=1)
    c, pid = decoding(meta, profile="ieee80211b/long") # 22 MHz of channel at 2 MS/s
    c.step()
    assert "needs" in dict(c.latest[pid].readout)["Decode"]


# --- what a signal is, and how it is cut in time (the background analyses) --- #
def one(name, analysis: dict | None = None, **settings):
    """A source and one plot with its own settings (and the Analysis globals)"""
    from pyspecan.plots.base import default_globals
    model = FakeModel(fs=FS, nfft=1024)
    src = Source(model)
    return model, src, [PLOTS.get(name)(src, globals=default_globals(**(analysis or {})), **settings)]

def settled(model, src, plots, sig, blocks=4, block=BLOCK):
    """Like run, each plot's background analysis waited for after every block, then rendered once more"""
    for i in range(blocks):
        model.samples = sig[i * block:(i + 1) * block]
        src.tick()
        for p in plots:
            p.update()
            p.job.wait(60)
    return [p.update() for p in plots]

def ofdm(n, nfft=64, cp=16, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n // (nfft + cp) + 1):
        X = np.zeros(nfft, complex)
        X[4:nfft - 4] = QPSK[rng.integers(0, 4, nfft - 8)]
        t = np.fft.ifft(X) * np.sqrt(nfft)
        out.append(np.concatenate((t[-cp:], t)))
    x = np.concatenate(out)[:n]
    return (x + 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)

@need_rpps
@need_config
def test_waveform_id_names_a_single_carrier_by_its_cumulants():
    model, src, plots = setup("Waveform ID")
    frame, = settled(model, src, plots, capture(tone=False))
    readout = dict(frame.readout)
    assert readout["Is"] == "QPSK, a single carrier"
    rows = {r.cells[0]: r.cells[1] for r in frame.table.rows}
    assert rows["Cumulants"].startswith("QPSK") and rows["Lock"].startswith("qpsk at 50 kBd")
    assert frame.axes[0].xfmt == "freq" and frame.axes[0].traces

@need_rpps
@need_config
def test_waveform_id_finds_ofdm_by_its_cyclic_prefix():
    model, src, plots = one("Waveform ID", {"dsp_freq": "0", "dsp_bw": "900k"})
    frame, = settled(model, src, plots, ofdm(BLOCK * 4), blocks=2)
    assert dict(frame.readout)["Is"].startswith("OFDM")
    rows = {r.cells[0]: r.cells[1] for r in frame.table.rows}
    assert "Tu 64.0" in rows["OFDM"] and "Lock" not in rows # not a single carrier: no lock tried

@need_rpps
def test_hopping_finds_the_hop_set_and_dwell():
    rng = np.random.default_rng(3)
    n, dwell = BLOCK * 4, 2000
    f = np.repeat(rng.choice(np.arange(-4, 4) * 50e3, n // dwell + 1), dwell)[:n]
    x = modulated(QPSK, n, 10e3, 0) * np.exp(2j * np.pi * np.cumsum(f) / FS)
    x = (x + 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    model, src, plots = setup("Hopping")
    frame, = settled(model, src, plots, x)
    readout = dict(frame.readout)
    assert readout["Hopping"] == "yes"
    assert readout["Spacing"].startswith(("49.", "50.")) and readout["Dwell"].startswith("2.0")
    assert frame.axes[0].image is not None and frame.axes[0].bands # dwells boxed on the short-time spectrum
    assert len(frame.table.rows) >= 6 and len(frame.axes[1].bands) == len(frame.table.rows) # visits per channel

@need_rpps
def test_hopping_says_when_the_block_is_too_short():
    model, src, plots = one("Hopping", nfft="2048")
    model.samples = capture()[:4000]
    src.tick()
    frame = plots[0].update()
    assert "shorter than 4 FFTs" in dict(frame.readout)["Hopping"]

def tdma(bursts=10, period=5000, sym=300, sps=10, f0=50e3, seed=4):
    """QPSK bursts sharing a 48 symbol preamble, one every `period` samples"""
    from rpps.signal.filters.shaping import rrc_pulse
    rng = np.random.default_rng(seed)
    pre = QPSK[rng.integers(0, 4, 48)]
    x = np.zeros(bursts * period, complex)
    h = rrc_pulse(np.arange(-8 * sps, 8 * sps + 1) / sps, 0.35)
    for k in range(bursts):
        s = np.concatenate((pre, QPSK[rng.integers(0, 4, sym)]))
        up = np.zeros(len(s) * sps, complex)
        up[::sps] = s
        w = np.convolve(up, h, "same") * np.exp(1j * rng.uniform(0, 2 * np.pi))
        x[k * period + 100:k * period + 100 + len(w)] += w
    x = x * np.exp(2j * np.pi * f0 * np.arange(len(x)) / FS)
    return (x + 0.01 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)

@need_rpps
@need_config
def test_bursts_demodulates_each_burst_and_finds_the_frame():
    model, src, plots = one("Bursts", {"dsp_freq": "50k", "dsp_bw": "160k"})
    frame, = settled(model, src, plots, tdma(), blocks=1, block=50000) # 10 bursts a block
    readout = dict(frame.readout)
    assert readout["Mod"] == "qpsk" and readout["Baud"].startswith("100") and readout["Frame"] == "5 ms"
    ok = [r for r in frame.table.rows if r.cells[4] != "-"]
    assert len(ok) >= 2 and all(float(r.cells[4].rstrip("%")) < 15 for r in ok) # EVM
    power, iq = frame.axes
    assert power.bands and iq.square and {t.name for t in iq.traces} == {"data", "preamble"}

@need_rpps
def test_bursts_says_why_on_a_continuous_signal():
    model, src, plots = setup("Bursts")
    frame, = settled(model, src, plots, capture(tone=False), blocks=2)
    assert "Analysis" in dict(frame.readout) and frame.axes[0].traces # rpps' reason, and the power it looked at

def framed(n_frames=400, period=200, uw_len=24, sps=8, f0=100e3, seed=5):
    from rpps.signal.filters.shaping import rrc_pulse
    rng = np.random.default_rng(seed)
    uw = QPSK[rng.integers(0, 4, uw_len)]
    s = np.concatenate([np.concatenate((uw, QPSK[rng.integers(0, 4, period - uw_len)])) for _ in range(n_frames)])
    up = np.zeros(len(s) * sps, complex)
    up[::sps] = s
    x = np.convolve(up, rrc_pulse(np.arange(-8 * sps, 8 * sps + 1) / sps, 0.35), "same")
    x = x * np.exp(2j * np.pi * f0 * np.arange(len(x)) / FS)
    return (x + 0.02 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)

@need_rpps
def test_frame_raster_finds_the_period_and_unique_word_over_blocks():
    model, src, plots = one("Frame Raster", interval=0) # every block
    frame, = settled(model, src, plots, framed(), blocks=10)
    readout = dict(frame.readout)
    assert readout["Period"].startswith("200 symbols") and readout["Unique word"].startswith("24 symbols")
    assert int(readout["Symbols"]) > 2 * BLOCK / 8 # more than one block's: gathered over contiguous blocks
    raster, coherence = frame.axes
    assert raster.image is not None and raster.xmax == 200
    assert np.all(np.asarray(coherence.traces[0].y)[:24] > 0.9) # the unique word, at the start of every row

@need_rpps
def test_frame_raster_analyses_once_an_interval_of_signal():
    model, src, plots = one("Frame Raster", interval=0.03) # 30 ms: every third 12.5 ms block
    sig = framed()
    runs = []
    for i in range(10):
        model.samples = sig[i * BLOCK:(i + 1) * BLOCK]
        src.tick()
        plots[0].update()
        plots[0].job.wait(60)
        runs.append(plots[0].job.runs)
    started = np.flatnonzero(np.diff([0, *runs]))
    assert len(started) <= 5 and np.all(np.diff(started) >= 3) # not every block: 37.5 ms of signal between them

def test_frame_raster_draws_a_period_only_once_it_repeats():
    """One search's chance period does not flash a raster up, nor one miss take a confirmed one away"""
    from types import SimpleNamespace as NS

    from pyspecan.plots.dsp.structure.frames import Confirmer
    fr = Confirmer()
    res = lambda P: (NS(period=P) if P else None, None, None, [], 1000)
    for P in (257, 242, None, 6902):
        fr.feed(res(P))
        assert fr.shown is None, P # each period seen once
    fr.feed(res(6903)) # within a symbol: the same period
    assert fr.shown[0].period == 6903
    fr.feed(res(None)); fr.feed(res(4000))
    assert fr.shown is not None # missed fewer than DROP times: kept
    for _ in range(settings.dsp_structure_frames.DROP):
        fr.feed(res(None))
    assert fr.shown is None

@need_rpps
def test_found_signals_keep_their_numbers():
    """A signal is numbered by its survey id, the same however others come and go; one the search misses is still
    shown for HOLD blocks"""
    from pyspecan.plots.dsp.analyzer import analyzer
    model, src, _ = setup("PSD")
    an = analyzer(src)
    rng = np.random.default_rng(3)
    t = np.arange(BLOCK) / FS
    noise = lambda: 0.01 * (rng.standard_normal(BLOCK) + 1j * rng.standard_normal(BLOCK))
    def tone(f, bw=20e3): # a narrow band of noise: rpps' finder takes lines (tones) for spurs, not signals
        z = rng.standard_normal(BLOCK) + 1j * rng.standard_normal(BLOCK)
        Z = np.fft.fft(z)
        Z[np.abs(np.fft.fftfreq(BLOCK, 1 / FS)) > bw / 2] = 0
        z = np.fft.ifft(Z)
        return 0.3 * z / np.sqrt(np.mean(np.abs(z) ** 2)) * np.exp(2j * np.pi * f * t)
    def block(*freqs):
        model.samples = (noise() + sum(tone(f) for f in freqs)).astype(np.complex64)
        src.tick()
        return {round(s.signal.freq / 1e3): (s.number, s.missed) for s in an.signals()}
    first = block(-300e3, 100e3, 250e3)
    assert sorted(n for n, _ in first.values()) == [1, 2, 3]
    s250 = first[250]
    gone = block(-300e3, 250e3) # 100 kHz missed: still shown, its number kept
    assert gone[250] == s250 and gone[100] == (first[100][0], 1)
    back = block(-450e3, -300e3, 100e3, 250e3) # a new one: a number of its own, nobody renumbered
    assert back[100] == first[100] and back[250] == s250 and back[-450][0] == 4
    for _ in range(settings.dsp_analyzer.HOLD + 1):
        shown = block(-300e3, 250e3)
    assert 100 not in shown and -450 not in shown and shown[250] == s250

@need_rpps
@need_config
def test_signal_profile_captures_then_lists_the_steps():
    model, src, plots = one("Signal Profile", capture=0.04)
    sig = capture(tone=False)
    model.samples = sig[:BLOCK]
    src.tick()
    first = plots[0].update()
    assert dict(first.readout)["Status"].startswith("capturing") and first.axes[0].traces # the block meanwhile
    frame, = settled(model, src, plots, sig, blocks=4)
    steps = [r.cells[2] for r in frame.table.rows]
    assert steps[:3] == ["", "channel", "acquire"] # a profile's head row, then its steps
    assert "QPSK" in frame.table.rows[2].cells[3] and frame.axes[0].bands
    plots[0].act("run") # again
    assert dict(plots[0].update().readout)["Status"].startswith("capturing")

@need_rpps
def test_a_job_drops_the_result_of_an_old_selection():
    import threading

    from pyspecan.plots.dsp.common import Job
    job, go = Job("test"), threading.Event()
    job.submit(lambda: go.wait(5) and "old")
    assert job.busy and not job.submit(lambda: "busy")
    job.clear()
    go.set()
    job.wait(5)
    assert job.result is None # finished unseen
    job.submit(lambda: (_ for _ in ()).throw(ValueError("why not")))
    job.wait(5)
    assert job.error == "why not" and dict(job.readout())["Analysis"] == "why not"

@need_rpps
def test_a_job_is_reused_not_replaced_and_publishes_one_moment():
    import threading

    from pyspecan.plots.dsp.common import Job
    job, go = Job.renew(None, "test"), threading.Event()
    assert Job.renew(job, "test") is job # starting over beside a run under way must not make a second job
    job.submit(lambda: go.wait(5) and "old")
    assert Job.renew(job, "test") is job and job.busy
    go.set()
    job.wait(5)
    assert job.snapshot() == (None, "", None, 0) # the cleared run finished unseen: no result, no run counted
    job.submit(lambda: "new")
    job.wait(5)
    result, error, took, runs = job.snapshot()
    assert (result, error, runs) == ("new", "", 1) and took is not None

@need_rpps
def test_a_failed_search_runs_once_a_block_however_many_plots_ask(monkeypatch):
    from rpps.sync import Lock as RppsLock
    calls = []
    find = RppsLock.find
    def counted(*a, **k):
        calls.append(1)
        return find(*a, **k)
    monkeypatch.setattr(RppsLock, "find", staticmethod(counted))
    model, src, plots = setup("Constellation", "Constellation Density", "Error Vector", dsp_freq="-200k", dsp_bw="20k") # the tone
    run(model, src, plots, capture(), blocks=1)
    assert len(calls) == 1 # not one a plot
    run(model, src, plots, capture(), blocks=1)
    assert len(calls) == 2 # and again with the next block


# --- the wireless standards as Decode presets --- #
def test_standards_turn_a_channel_number_into_a_frequency():
    from pyspecan.plots.dsp import standards as st
    assert st.frequency("BLE advertising", 38) == 2426e6 and st.frequency("BLE advertising") == 2402e6
    assert st.frequency("Wi-Fi 2.4 GHz 11n", 1) == 2412e6 and st.frequency("Wi-Fi 2.4 GHz 11n") == 2437e6
    assert st.frequency("Wi-Fi 2.4 GHz 11b", 14) == 2484e6
    assert st.frequency("Wi-Fi 5 GHz 11a", 36) == 5180e6 and st.frequency("Wi-Fi 5 GHz 11n", 149) == 5745e6
    assert st.frequency("ZigBee 802.15.4", 11) == 2405e6 and st.frequency("ZigBee 802.15.4", 26) == 2480e6
    assert st.frequency("LTE downlink") is None # the cell is where the analyzer is tuned
    assert st.frequency("DECT", 0) == 1897.344e6 and abs(st.frequency("DECT", 9) - 1881.792e6) < 1
    assert st.frequency("Bluetooth BR ACL", 0) == 2402e6 and st.frequency("Bluetooth EDR", 78) == 2480e6
    assert st.frequency("Wi-Fi 5 GHz 11ax", 149) == 5745e6 and st.frequency("BLE coded advertising", 39) == 2480e6
    assert st.frequency("GPS L1C") is None
    for name, bad in (("BLE advertising", 10), ("Wi-Fi 2.4 GHz 11n", 15), ("Wi-Fi 5 GHz 11a", 37), ("Wi-Fi 5 GHz 11a", 148), ("ZigBee 802.15.4", 27)):
        with pytest.raises(ValueError):
            st.frequency(name, bad)
    with pytest.raises(ValueError, match="unknown standard"):
        st.standard("Nope")

@need_rpps
@need_config
def test_every_standard_names_a_profile_rpps_has():
    from pyspecan.plots.dsp import standards as st
    from pyspecan.plots.dsp.decode import catalogue
    have = {p.name for p in catalogue()}
    assert all(s.profile in have for s in st.STANDARDS.values())

@need_rpps
@need_config
def test_decode_reads_ble_advertising_by_the_standard_at_its_channel_offset(tmp_path):
    import rpps as rp
    from pysdrlib import FileSink
    rng = np.random.default_rng(11)
    p = rp.profile.load("ble/adv", channel=38)
    tx, waves, pdus = p.tx(), [], [bytes(rng.integers(0, 256, n).astype(np.uint8)) for n in (6, 20, 12)]
    for pdu in pdus:
        waves.append(tx(rp.Data(pdu, Fs=1e6, sps=1), fields={"type": 2, "txadd": 1}).data)
    last = tx.flush()
    fs = last.Fs
    x = np.concatenate([np.zeros(4000, np.complex64)] + waves + [last.data, np.zeros(40000, np.complex64)]).astype(np.complex64)
    x = x * np.exp(-2j * np.pi * 1e6 * np.arange(len(x)) / fs).astype(np.complex64) # channel 38 sits 1 MHz below the tuning
    x = (x + 0.01 * (rng.standard_normal(len(x)) + 1j * rng.standard_normal(len(x)))).astype(np.complex64)
    with FileSink(tmp_path / "ble.sigmf", rate=fs, freq=2427e6) as out:
        out.write(x)
    c, pid = decoding(tmp_path / "ble.sigmf-meta", standard="BLE advertising", number=38)
    while c.step():
        pass
    f = c.latest[pid]
    r = dict(f.readout)
    assert r["Standard"] == "BLE advertising" and r["Profile"] == "ble/adv" and r["Channel"].startswith("2.426")
    assert r["Messages"].startswith("3 good"), r
    assert {row.cells[4] for row in f.table.rows} >= {pdus[1].hex()[:64]}
    c.set_plot(pid, "number", 39) # 2.48 GHz is outside the span: says so
    c.command("reset")
    c.step()
    assert "outside the span" in dict(c.latest[pid].readout)["Decode"]
    c.set_plot(pid, "number", 38)
    c.set_plot(pid, "profile", "ble/adv_2m") # a profile set wins over the standard's
    c.command("reset")
    c.step()
    assert dict(c.latest[pid].readout)["Profile"] == "ble/adv_2m"

@need_config
def test_decode_says_when_rpps_lacks_the_standards_profile(tmp_path, monkeypatch):
    from pysdrlib import FileSink

    from pyspecan.plots.dsp import standards as st
    monkeypatch.setitem(st.STANDARDS, "LoRa", st.Standard("lora/from_the_future")) # a standard from a newer rpps
    with FileSink(tmp_path / "x.sigmf", rate=4e6, freq=2.4e9) as out:
        out.write(np.zeros(40000, np.complex64))
    c, pid = decoding(tmp_path / "x.sigmf-meta", standard="LoRa")
    c.step()
    assert "is missing from rpps" in dict(c.latest[pid].readout)["Decode"]

@need_rpps
def test_decode_without_any_profiles_says_so_and_does_not_crash(tmp_path, monkeypatch):
    import rpps.profile
    from pysdrlib import FileSink

    from pyspecan.plots.dsp import decode
    from pyspecan.plots.dsp import standards as st
    monkeypatch.setattr(decode, "_CATALOGUE", [])
    monkeypatch.setattr(rpps.profile, "catalogue", lambda: []) # rpps with nothing to list
    monkeypatch.setitem(st.STANDARDS, "LoRa", st.Standard("lora/not_shipped"))
    with FileSink(tmp_path / "x.sigmf", rate=4e6, freq=2.4e9) as out:
        out.write(np.zeros(40000, np.complex64))
    c, pid = decoding(tmp_path / "x.sigmf-meta")
    c.step() # no profile chosen: the table would list them
    assert "no profiles" in dict(c.latest[pid].readout)["Decode"]
    with pytest.raises(ValueError, match="no profiles"):
        c.set_plot(pid, "profile", "adsb/mode_s")
    c.set_plot(pid, "standard", "LoRa") # a standard names a profile that is not there to load
    c.step()
    assert "is missing from rpps" in dict(c.latest[pid].readout)["Decode"]
