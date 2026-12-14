import json

import numpy as np
import pytest

from conftest import FakeModel
from pyspecan.plots import PLOTS, PlotSet, Scroller, Source, available
from pyspecan.plots.drag import Drag, preview
from pyspecan.plots.frame import Axis, Band, Frame, Image, fmt_time
from pyspecan.plots.freq import to_psd
from pyspecan.plots.markers.band import _Band as BandPresets
from pyspecan.plots.settings import HAVE_RPPS
from pyspecan.plots.source import Stream
from pyspecan.utils.vbw import vbw, vbw_rows


def ref_psd(samples, Fs=1.0, vbw=None, win="blackman"):
    """Straightforward windowed periodogram in dB/Hz, what the plots are checked against"""
    from pyspecan.measure.windows import WindowLUT
    from pyspecan.utils.vbw import vbw as _vbw
    n = len(samples)
    out = np.fft.fftshift(10.0*np.log10(np.abs(np.fft.fft(samples * WindowLUT[win](n)))**2 / (n*Fs)))
    return out if vbw is None else _vbw(out, vbw)

def tone(n, f=0.1, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    return (np.exp(2j*np.pi*f*t) + 0.05*(rng.standard_normal(n) + 1j*rng.standard_normal(n))).astype(np.complex64)

def feed(source, model, block):
    model.samples = block
    source.tick()

# --- streams --- #
def take(stream, samples, seq, last=False):
    """The spectra of the frames block `seq` completes"""
    stream.advance(samples, seq)
    return stream.frames(last)

@pytest.mark.parametrize("hop", [64, 25])
def test_stream_frames_do_not_depend_on_block_boundaries(hop):
    sig = tone(1000)
    nfft = 64
    whole = take(Stream(nfft, hop, "blackman"), sig, 0)
    assert len(whole) == (1000 - nfft)//hop + 1

    stream = Stream(nfft, hop, "blackman")
    parts, i, seq = [], 0, 0
    for size in (7, 130, 63, 200, 1, 99, 500):
        parts.append(take(stream, sig[i:i+size], seq))
        i, seq = i + size, seq + 1
    parts.append(take(stream, sig[i:], seq))
    got = np.concatenate([p for p in parts if len(p)])
    np.testing.assert_allclose(got, whole, atol=1e-4)

def test_stream_gap_drops_carry():
    stream = Stream(8, 8, "rect")
    take(stream, np.ones(12, np.complex64), 0)       # 4 samples carried
    out = take(stream, np.ones(8, np.complex64), 5)  # missed blocks
    assert len(out) == 1 and not stream.carry.size

def test_stream_caches_per_tick():
    stream = Stream(8, 8, "rect")
    a = take(stream, np.ones(16, np.complex64), 0)
    assert take(stream, np.ones(16, np.complex64), 0) is a

def test_stream_centers_like_fftshift_and_the_last_frame_alone_is_the_same():
    from pyspecan.measure.windows import WindowLUT
    sig = tone(1000)
    for nfft in (64, 63): # an even size folds the centering into the window, an odd one shifts the result
        stream = Stream(nfft, nfft, "blackman")
        stream.advance(sig, 0)
        last = stream.frames(last=True)
        every = stream.frames()
        k = len(every) - 1
        frame = sig[k * nfft:(k + 1) * nfft] * WindowLUT["blackman"](nfft)
        np.testing.assert_allclose(every[-1], np.fft.fftshift(np.fft.fft(frame)), atol=1e-3)
        assert last.shape == (1, nfft)
        np.testing.assert_allclose(last[0], every[-1], atol=1e-4)
        assert not every.flags.writeable # shared by every plot: nobody may change it

def test_source_shares_streams_between_plots():
    model = FakeModel()
    src = Source(model)
    feed(src, model, tone(512))
    assert src.spectra("swept", "blackman") is src.spectra("swept", "blackman")
    assert src.spectra("swept", "blackman").shape == (8, 64)
    assert src.spectra("rt", "blackman").shape == ((512 - 64)//32 + 1, 64)

# --- psd --- #
def test_to_psd_matches_reference():
    model = FakeModel()
    src = Source(model)
    sig = tone(64)
    feed(src, model, sig)
    got = to_psd(src.spectra("swept", "blackman"), model.fs)[0]
    # the reference divides by N*fs, to_psd by fs*sum(w^2): the window power correction
    w = np.blackman(64)
    corr = 10*np.log10(64 / np.sum(w**2))
    np.testing.assert_allclose(got, ref_psd(sig, model.fs, None, "blackman") + corr, atol=1e-3)

@pytest.mark.parametrize("smooth", [0.5, 3, 10, 40])
def test_vbw_rows_matches_vbw(smooth):
    rng = np.random.default_rng(1)
    data = rng.standard_normal((5, 200)) * 10 - 60
    got = vbw_rows(data, smooth)
    for row, g in zip(data, got, strict=True):
        np.testing.assert_allclose(g, vbw(row, smooth), atol=1e-6)

# --- settings --- #
def test_settings_validate():
    psd = PLOTS.get("PSD")(Source(FakeModel()))
    psd.set("scale_div", "5")
    assert psd.scale_div == 5.0
    with pytest.raises(ValueError):
        psd.set("scale_div", "0")
    with pytest.raises(ValueError):
        psd.set("window", "nope")
    with pytest.raises(ValueError):
        psd.set("bogus", 1)
    psd.set("ref_level", "auto")
    assert psd.ref_level == "auto"
    psd.set("ref_level", "-30")
    assert psd.ref_level == -30.0
    psd.set("enabled", False)
    assert psd.update() is None

def test_bad_initial_value_raises():
    assert PLOTS.get("PSD")(Source(FakeModel()), vbw="3").vbw == 3.0
    with pytest.raises(ValueError, match="Window"):
        PLOTS.get("PSD")(Source(FakeModel()), window="nope")

def test_setting_reset_flag():
    model = FakeModel()
    src = Source(model)
    psd = PLOTS.get("PSD")(src, vbw=0)
    feed(src, model, tone(256))
    psd.update()
    assert psd.trace_data(1) is not None # trace 2: max hold
    psd.set("vbw", 5) # reset=True
    assert psd.trace_data(1) is None

# --- plots --- #
@pytest.mark.parametrize("name", PLOTS.names())
def test_every_plot_renders_json(name):
    model = FakeModel(nfft=64)
    src = Source(model)
    plot = PLOTS.get(name)(src, x=64, y=32)
    for i in range(3):
        feed(src, model, tone(400, seed=i))
        frame = plot.update()
        assert frame is not None and frame.axes
        assert frame.features() <= PLOTS.get(name).FEATURES
        json.dumps(frame.to_dict())
    plot.reset()
    for i in range(2): # what the plot keeps while rendering must not take the name of one of its settings
        feed(src, model, tone(400, seed=i))
        plot.update()
    assert not set(plot.__dict__) & {s.key for s in plot.SETTINGS}, set(plot.__dict__) & {s.key for s in plot.SETTINGS}

def test_a_setting_named_like_a_method_is_refused():
    from pyspecan.plots import Plot, plot
    from pyspecan.plots.settings import Setting
    with pytest.raises(TypeError, match="smooth"):
        @plot("Clashing")
        class Clashing(Plot):
            SETTINGS = (Setting("smooth", "Smooth", "check", default=False),)
            def smooth(self):
                return 1

def test_plots_wait_for_a_full_frame():
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src)
    feed(src, model, tone(30))
    assert psd.update() is None
    feed(src, model, tone(40)) # 70 samples with the carry
    assert psd.update() is not None

def test_swept_and_rt_plots_run_together():
    model = FakeModel(nfft=64)
    src = Source(model)
    plots = PlotSet(src)
    a, b = plots.add("PSD"), plots.add("Persistence")
    feed(src, model, tone(512))
    frames = plots.update()
    assert set(frames) == {a, b}
    assert len(frames[a].axes[0].traces[0].y) == 64

def test_spectrogram_adds_one_row_per_refresh():
    model = FakeModel(nfft=64)
    src = Source(model)
    swept = PLOTS.get("Spectrogram")(src)
    rt = PLOTS.get("RT Spectrogram")(src)
    feed(src, model, tone(64*5))
    assert swept.update().axes[0].image.data.shape == (1, 64) # the last frame, as the PSD shows
    assert rt.update().axes[0].image.data.shape == (1, 64)

def test_hold_sees_every_frame():
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, vbw=0, ref_level=0)
    loud = tone(64)
    quiet = tone(64) * 0.01
    feed(src, model, np.concatenate((loud, quiet, quiet))) # loud frame is not the one displayed
    frame = psd.update()
    shown = frame.axes[0].traces[-1].y
    held = next(t for t in frame.axes[0].traces if t.name == "t2").y # max hold
    assert held.max() > shown.max() + 20

def _psd_traces(**kw):
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, vbw=0, ref_level=0, points=0, **kw)
    def step(scale):
        feed(src, model, tone(64) * scale)
        f = psd.update()
        return {t.name: t for t in f.axes[0].traces}, f
    return psd, step

def test_trace_modes():
    psd, step = _psd_traces(t1_mode="clear/write", t2_mode="max hold", t3_mode="min hold", t4_mode="average", avg_count=2)
    step(1.0)
    tr, f = step(0.01) # 40 dB down
    peak = lambda name: float(tr[name].y.max())
    assert peak("t2") > peak("t1") + 35 and abs(peak("t3") - peak("t1")) < 1 # max keeps the loud one, min follows down
    assert peak("t2") > peak("t4") > peak("t1") # the average of the two
    assert [t.color for t in f.axes[0].traces] == ["#5cb85c", "#5b9bd5", "#d9534f", "#e6d84a"] # 4..1, the marker trace last
    assert _readout(f)["Avg"].startswith("2/2")

def test_view_freezes_blank_hides_and_a_new_mode_starts_over():
    psd, step = _psd_traces(t3_mode="blank")
    step(1.0)
    psd.set("t2_mode", "view") # keeps the hold it had
    tr, _ = step(0.01)
    assert "t3" not in tr and float(tr["t2"].y.max()) > float(tr["t1"].y.max()) + 35
    psd.set("t2_mode", "max hold") # starts over
    tr, _ = step(0.01)
    assert abs(float(tr["t2"].y.max()) - float(tr["t1"].y.max())) < 1

def test_markers_read_the_marker_trace():
    psd, step = _psd_traces(marker_trace="2")
    step(1.0)
    tr, f = step(0.01)
    assert np.array_equal(psd.last, psd.trace_data(1)) and f.axes[0].traces[-1].name == "t2"
    psd.set("t2_mode", "blank")
    psd.set("marker_trace", "2")
    _, f = step(0.01)
    assert psd.last is not None # blank keeps what it had: markers still read it, it is just not drawn
    assert all(t.name != "t2" for t in f.axes[0].traces)

def test_settings_from_before_traces_still_load():
    from pyspecan.plots import layout
    psd = PLOTS.get("PSD")(Source(FakeModel()), show_max=False, show_min=True, avg="log")
    assert (psd.t1_mode, psd.t2_mode, psd.t3_mode, psd.avg) == ("average", "blank", "min hold", "log")
    assert PLOTS.get("PSD")(Source(FakeModel()), avg="off").t1_mode == "clear/write"
    spec = layout.parse_inline(["PSD show_max=off avg=power"])
    layout.validate(spec)
    assert spec.tabs[0].root.settings == {"t2_mode": "blank", "avg": "power", "t1_mode": "average"}

def test_available_filters_by_features():
    assert "IQ 3D" not in available({"line", "scatter", "image"})
    assert "IQ 3D" in available({"line", "scatter", "image", "3d"})
    assert available(set()) == []

# --- scroller --- #
def test_scroller_newest_on_top():
    sc = Scroller()
    one = lambda v, n=1: Image(np.full((n, 3), v, np.uint8), scroll=True, rows=4)
    sc.apply(one(1))
    sc.apply(one(2))
    buf = sc.apply(Image(np.array([[3]*3, [4]*3], np.uint8), scroll=True, rows=4))
    assert buf[:, 0].tolist() == [4, 3, 2, 1]
    buf = sc.apply(Image(np.full((9, 3), 7, np.uint8), scroll=True, rows=4))
    assert buf[:, 0].tolist() == [7, 7, 7, 7]
    buf = sc.apply(Image(np.full((1, 3), 9, np.uint8), scroll=True, rows=4, clear=True))
    assert buf[:, 0].tolist() == [9, 0, 0, 0]

# --- layout --- #
def _plotset(n):
    plots = PlotSet(Source(FakeModel()))
    ids = [plots.add("PSD") for _ in range(n)]
    return plots, ids

def _outline(plots, tab=None):
    from pyspecan.plots import tree
    return tree.outline(plots.tabs[plots.active if tab is None else tab].root)

def test_move_docks_beside_a_plot():
    plots, (a, b, c) = _plotset(3)
    assert _outline(plots) == f"{a} / {b} / {c}"
    plots.move(c, a, "right")
    assert _outline(plots) == f"({a} | {c}) / {b}"
    plots.move(b, a, "left")
    assert _outline(plots) == f"{b} | {a} | {c}"   # the emptied split is gone
    plots.move(a, c, "below")
    assert _outline(plots) == f"{b} | ({c} / {a})" # b is as tall as c and a together
    plots.move(b, c, "above")
    assert _outline(plots) == f"{b} / {c} / {a}"
    plots.move(b, None, "end")
    assert _outline(plots) == f"{c} / {a} / {b}"

def test_docking_shares_the_targets_space():
    plots, (a, b) = _plotset(2)
    plots.resize(0, [], [3, 1])
    assert plots.tabs[0].root.sizes == pytest.approx([0.75, 0.25])
    c = plots.add("FFT", target=a, where="below")    # beside a in its split: half of a's share
    assert _outline(plots) == f"{a} / {c} / {b}" and plots.tabs[0].root.sizes == pytest.approx([0.375, 0.375, 0.25])
    plots.remove(c)                                  # its neighbours share what it had
    assert plots.tabs[0].root.sizes == pytest.approx([0.6, 0.4])
    for bad in (([], [1]), ([], [1, 0]), ([0], [1, 1])):
        with pytest.raises(ValueError):
            plots.resize(0, *bad)

def test_tabs_hold_plots_and_only_the_shown_one_renders():
    plots, (a, b) = _plotset(2)
    t = plots.add_tab("Other")
    assert [x.name for x in plots.tabs] == ["Main", "Other"] and plots.active == 0
    plots.move(b, None, "tab", tab=t)
    assert plots.visible() == [a] and plots.tab_of(b) == t
    c = plots.add("FFT", tab=t)
    assert _outline(plots, t) == f"{b} / {c}"
    calls = []
    for pid in (a, b, c):
        plots.get(pid).update = lambda pid=pid: calls.append(pid)
    plots.update()
    assert calls == [a]                              # the hidden tab costs nothing
    plots.show_tab(t)
    calls.clear()
    plots.update()
    assert calls == [b, c]
    plots.move(a, c, "right")                        # docking beside a plot of another tab moves it there
    assert _outline(plots, t) == f"{b} / ({c} | {a})" and plots.tabs[0].root is None
    assert plots.add_tab() == 2 and plots.tabs[2].name == "Tab 3"
    plots.rename_tab(2, " Spare ")
    plots.move_tab(2, 0)
    assert [x.name for x in plots.tabs] == ["Spare", "Main", "Other"] and plots.active == 2 # still the shown one
    plots.remove_tab(2)                              # the shown one, with its plots
    assert [x.name for x in plots.tabs] == ["Spare", "Main"] and plots.active == 1 and list(plots.plots) == []
    plots.remove_tab(0)
    with pytest.raises(ValueError, match="last tab"):
        plots.remove_tab(0)
    for bad in (lambda: plots.show_tab(5), lambda: plots.rename_tab(0, ""), lambda: plots.move(a, None, "tab"),
                lambda: plots.add("PSD", tab=3)):
        with pytest.raises(ValueError):
            bad()

def test_links_reach_across_tabs():
    plots, (a, b) = _plotset(2)
    plots.move(b, None, "tab", tab=plots.add_tab())
    plots.link(a, b)
    plots.set(a, "ref_level", -20)
    assert plots.get(b).ref_level == -20

def test_move_noops_and_errors():
    plots, (a, b) = _plotset(2)
    plots.move(a, a, "left")
    assert _outline(plots) == f"{a} / {b}"
    for bad in (("zz", a, "left"), (a, "zz", "left"), (a, b, "diagonal")):
        with pytest.raises(ValueError):
            plots.move(*bad)
    assert _outline(plots) == f"{a} / {b}"
    plots.remove(a)
    assert _outline(plots) == b

def test_psd_is_the_last_swept_frame():
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src)
    feed(src, model, tone(64*3))
    frame = psd.update()
    from pyspecan.utils.vbw import vbw_rows
    swept = to_psd(src.spectra("swept", psd.window), model.fs)
    np.testing.assert_allclose(frame.axes[0].traces[-1].y, vbw_rows(swept, psd.vbw_bins())[-1], atol=1e-4) # (single precision)

def test_frame_markers_bands_readout_round_trip():
    import json

    from pyspecan.plots.frame import Axis, Band, Frame, Marker
    ax = Axis(yfmt="log10", markers=[Marker(1.5, -20.0, "M1"), Marker(2.0, kind="vline")], bands=[Band(1.0, 2.0, label="ch")])
    d = json.loads(json.dumps(Frame([ax], readout=[("Power", "-3.2 dBm")]).to_dict()))
    assert d["readout"] == [["Power", "-3.2 dBm"]]
    a = d["axes"][0]
    assert a["yfmt"] == "log10" and a["markers"][0]["label"] == "M1" and a["markers"][1]["kind"] == "vline"
    assert a["bands"][0]["lo"] == 1.0 and a["bands"][0]["label"] == "ch"
    assert Frame([Axis()]).to_dict()["readout"] == [] and Frame([Axis()]).features() == set()

# --- measurement plots --- #
def _two_tones(n, nfft=1024, fs=1000.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    x = 0.5*np.exp(2j*np.pi*(100.0/fs)*t) + 0.1*np.exp(2j*np.pi*(-200.0/fs)*t)
    return (x + 0.001*(rng.standard_normal(n) + 1j*rng.standard_normal(n))).astype(np.complex64)

def _readout(frame):
    return dict(frame.readout)

def _table(frame):
    """{marker id: [cells of its rows...]} of a frame's marker table"""
    out, cur = {}, None
    for r in frame.table.rows:
        cur = r.id or cur
        out.setdefault(cur, []).append(r.cells)
    return out

def test_psd_unit_dbfs_reads_tone_amplitude_and_rbw():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, unit="dBFS", window="flattop", vbw=0, points=0)
    psd.markers.add("peak", rank=1)
    psd.markers.add("peak", rank=2)
    feed(src, model, _two_tones(4096))
    f = psd.update()
    assert f.axes[0].traces[-1].y.max() == pytest.approx(20*np.log10(0.5), abs=0.1)
    assert [m.label for m in f.axes[0].markers] == ["M1", "M2"]
    assert f.axes[0].markers[0].x == pytest.approx(100.0, abs=1.0)
    assert f.axes[0].markers[1].x == pytest.approx(-200.0, abs=1.0)
    assert _readout(f)["RBW"].endswith("Hz")
    t = _table(f)
    assert f.table.columns[:3] == ["", "Type", "Freq"] and t["M1"][0][:2] == ["M1", "peak"] and "dBFS" in t["M1"][0][3]

def test_no_markers_no_table():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src)
    feed(src, model, _two_tones(4096))
    assert psd.update().table is None

def test_marker_set_add_edit_remove():
    psd = PLOTS.get("PSD")(Source(FakeModel()))
    a = psd.markers.add("point", freq="1.2k")
    assert a == "M1" and psd.markers.add("channel") == "M2"
    psd.markers.set("m1", "freq", "-300")
    assert psd.markers.items["M1"]["params"]["freq"] == "-300"
    for bad in (("point", {"nope": 1}), ("nope", {})):
        with pytest.raises(ValueError):
            psd.markers.add(bad[0], **bad[1])
    with pytest.raises(ValueError):
        psd.markers.set("M1", "freq", "abc")
    with pytest.raises(ValueError):
        psd.markers.set("M1", "bw", "1k")
    psd.markers.remove("M1")
    assert [m["id"] for m in psd.markers.describe()] == ["M2"]
    assert psd.markers.add("point") == "M3" # ids are not reused
    d = psd.markers.describe()[0]
    assert d["kind"] == "channel" and {f["key"] for f in d["fields"]} == {"freq", "bw", "preset", "filter", "rolloff"}
    assert not PLOTS.get("FFT")(Source(FakeModel())).MARKERS

def test_delta_fixed_and_per_hz():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, points=0)
    psd.markers.add("peak")
    psd.markers.add("delta", freq="-200", ref="M1")
    psd.markers.add("point", freq="100", noise=True)
    psd.markers.add("delta", ref="M9")
    feed(src, model, _two_tones(4096))
    t = _table(psd.update())
    assert t["M2"][0][3].startswith("-") and t["M2"][0][3].endswith("dB") and t["M2"][0][2].startswith("-")
    assert "dBFS/Hz" in t["M3"][0][3]
    assert "no marker M9" in t["M4"][0][3]

def test_peak_marker_without_enough_peaks():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, vbw=0)
    psd.markers.add("peak", rank=3, excursion=60)
    feed(src, model, _two_tones(4096))
    f = psd.update()
    assert _table(f)["M1"][0][3] == "no peak" and f.axes[0].markers == []

def test_average_and_detector_points():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, t1_mode="average", avg="power", avg_count=4, points=101, detector="peak")
    feed(src, model, _two_tones(4096))
    f = psd.update()
    assert len(f.axes[0].traces[-1].y) == 101
    assert _readout(f)["Avg"].startswith("4/4")
    assert len(psd.last) == 1024
    psd.set("avg_count", 8)
    assert psd._traces[0].avg is None # starts over

def test_reduced_traces_sit_on_the_bin_frequencies():
    """The detector's groups are drawn at the frequency of their center, so markers (at bin frequencies) sit on the line"""
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, points=10, detector="peak", vbw=0, t2_mode="blank", t3_mode="blank")
    psd.markers.add("peak")
    feed(src, model, _two_tones(4096, nfft=64))
    ax = psd.update().axes[0]
    t = ax.traces[-1]
    freqs = psd.bin_freqs(64)
    edges = np.linspace(0, 64, 11).astype(int)
    np.testing.assert_allclose(t.x, freqs[0] + (edges[:-1] + edges[1:] - 1) / 2 * (1000.0 / 64))
    peak = next(m for m in ax.markers if m.label == "M1")
    k = int(np.argmax(t.y))
    assert abs(t.x[k] - peak.x) <= (edges[k + 1] - edges[k]) / 2 * (1000.0 / 64) # within its own group
    full = PLOTS.get("PSD")(src, points=0)
    feed(src, model, _two_tones(4096, nfft=64))
    assert full.update().axes[0].traces[-1].x is None # one point per bin: spaced by the axis

def test_peak_threshold_is_a_level_line_to_drag():
    model = FakeModel(nfft=256)
    src = Source(model)
    psd, spg = PLOTS.get("PSD")(src), PLOTS.get("Spectrogram")(src)
    for p in (psd, spg):
        p.markers.add("peak", threshold="-40")
        p.markers.add("peak")
    feed(src, model, _two_tones(4096, nfft=256))
    lines = [m for m in psd.update().axes[0].markers if m.kind == "hline"]
    assert [(m.y, m.owner, m.edit) for m in lines] == [(-40.0, "M1", "threshold")] # only the marker with a threshold
    assert not any(m.kind == "hline" for m in spg.update().axes[0].markers) # no levels on a spectrogram

def test_channel_marker_matches_tone_power():
    model = FakeModel(nfft=1024)
    src = Source(model)
    plot = PLOTS.get("PSD")(src, unit="dBFS", window="flattop", vbw=0)
    plot.markers.add("channel", freq="100", bw="50")
    feed(src, model, _two_tones(4096))
    f = plot.update()
    rows = _table(f)["M1"]
    assert float(rows[0][3].split()[0]) == pytest.approx(20*np.log10(0.5), abs=0.3)
    assert rows[1][3].endswith("dBFS/Hz") and rows[1][0] == ""
    assert [(b.lo, b.hi) for b in f.axes[0].bands] == [(75.0, 125.0)]

def test_acpr_and_obw_markers():
    model = FakeModel(nfft=1024)
    src = Source(model)
    plot = PLOTS.get("PSD")(src, unit="dBFS", window="flattop", vbw=0)
    plot.markers.add("acpr", freq="100", bw="50", offsets="300, 700")
    plot.markers.add("obw", freq="100", span="200")
    feed(src, model, _two_tones(4096))
    f = plot.update()
    acpr = {r[2]: r[3] for r in _table(f)["M1"][1:]}
    assert float(acpr["-300 Hz"].split()[0]) == pytest.approx(20*np.log10(0.1/0.5), abs=0.5) # the -200 Hz tone
    assert float(acpr["+300 Hz"].split()[0]) < -40 # 400 Hz: only noise
    assert acpr["+700 Hz"] == "outside span" and acpr["-700 Hz"] == "outside span"
    assert len([b for b in f.axes[0].bands if b.label.startswith(("+", "-", "M1"))]) == 3 # main + the two that fit
    assert _table(f)["M2"][0][2] == "99%"
    assert any("centroid" in r[2] for r in _table(f)["M2"]) and any(r[2] == "total" for r in _table(f)["M2"])
    json.dumps(f.to_dict())

def test_markers_on_the_spectrograms():
    model = FakeModel(nfft=256)
    src = Source(model)
    for name in ("Spectrogram", "RT Spectrogram", "Persistence"):
        plot = PLOTS.get(name)(src, unit="dBFS", x=64, y=32)
        plot.markers.add("peak")
        plot.markers.add("channel", freq="100", bw="100")
        feed(src, model, _two_tones(2048))
        f = plot.update()
        ax = f.axes[0]
        assert ax.image is not None and [m.kind for m in ax.markers] == ["vline", "vline"] and ax.bands, name
        assert abs(ax.markers[0].x - 100.0) < 15, name
        assert set(_table(f)) == {"M1", "M2"}
        json.dumps(f.to_dict())

def test_ccdf_plot():
    model = FakeModel(nfft=64)
    src = Source(model)
    plot = PLOTS.get("CCDF")(src)
    rng = np.random.default_rng(0)
    for _ in range(5):
        feed(src, model, ((rng.standard_normal(20000) + 1j*rng.standard_normal(20000))/np.sqrt(2)).astype(np.complex64))
        f = plot.update()
    assert f.axes[0].yfmt == "log10" and {t.name for t in f.axes[0].traces} == {"gauss", "ccdf"}
    assert float(_readout(f)["1%"].split()[0]) == pytest.approx(6.6, abs=0.4)
    plot.set("bins", 500)
    assert plot.ccdf.total == 0

def test_power_vs_time_history():
    model = FakeModel(nfft=64)
    src = Source(model)
    plot = PLOTS.get("Power vs Time")(src, unit="dBFS", history=10, pvt_freq="100", pvt_bw="200")
    for i in range(3):
        feed(src, model, tone(400, f=0.1, seed=i))
        f = plot.update()
    y = f.axes[0].traces[0].y
    assert len(y) == 10
    assert f.axes[0].traces[0].x[-1] == 0
    assert _readout(f)["Peak"].endswith("dBFS")

def test_markers_read_the_unsmoothed_trace():
    model = FakeModel(nfft=1024)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, unit="dBFS", window="flattop") # default vbw smooths the drawn line
    psd.markers.add("peak")
    feed(src, model, _two_tones(4096))
    f = psd.update()
    assert float(_table(f)["M1"][0][3].split()[0]) == pytest.approx(20*np.log10(0.5), abs=0.2)
    assert f.axes[0].traces[-1].y.max() < f.axes[0].markers[0].y - 3 # the drawn line is smoothed

def test_markers_outside_the_span_say_so_instead_of_reading_the_floor():
    """After retuning, a marker placed for another frequency range has nothing to measure"""
    model = FakeModel(nfft=256)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, unit="dBFS", vbw=0)
    for kind, params in (("point", {"freq": "100k"}), ("delta", {"freq": "100k"}), ("channel", {"freq": "100k", "bw": "10k"}),
                         ("acpr", {"freq": "100k", "bw": "10k"}), ("obw", {"freq": "100k", "span": "10k"})):
        psd.markers.add(kind, **params) # the span is +-500 Hz
    psd.markers.add("channel", freq="0", bw="200")  # one inside, still measured
    feed(src, model, _two_tones(2048))
    f = psd.update()
    t = _table(f)
    for mid in ("M1", "M2", "M3", "M4", "M5"):
        assert t[mid][0][3] == "outside span", (mid, t[mid])
    assert "outside span" not in t["M6"][0][3] and float(t["M6"][0][3].split()[0]) > -100
    assert [b.owner for b in f.axes[0].bands] == ["M6"] and f.axes[0].markers == [m for m in f.axes[0].markers if m.owner == ""]
    json.dumps(f.to_dict())

# --- persistence --- #
def _pst_run(blocks, **kw):
    model = FakeModel(nfft=64, overlap=0.5)
    src = Source(model)
    p = PLOTS.get("Persistence")(src, **{"x": 0, "y": 100, "ref_level": 0, "scale_div": 10, **kw})
    frames = []
    for block in blocks:
        feed(src, model, block)
        frames.append(p.render().axes[0])
    return frames

def test_persistence_traces_live_and_max_hold():
    sig = tone(2000)
    quiet = (sig * 1e-4).astype(np.complex64)
    first, second = _pst_run([sig, quiet], show_live=True, show_max=True)
    live = {t.name: t for t in second.traces}
    assert set(live) == {"max", "live"}
    assert len(live["live"].y) == 64 == second.image.data.shape[1]
    assert (live["max"].y >= live["live"].y).all()
    assert live["max"].y.max() > live["live"].y.max() + 20 # the tone is still held after it is gone
    assert live["max"].alpha < 1
    assert _pst_run([sig])[0].traces == [] # off by default

def test_persistence_signal_goes_dark_at_once_and_leaves_a_ghost():
    sig = tone(2000)
    quiet = (sig * 1e-4).astype(np.complex64)
    a, b = _pst_run([sig, quiet], ghost=0.0)
    ga, gb = _pst_run([sig, quiet], ghost=0.4)
    old = (a.image.data > 0) & (b.image.data == 0)       # lit by the first block only
    assert old.any()
    assert (b.image.data[old] == 0).all()                # no ghost: dark at once
    assert (gb.image.data[old] > 0).all()                # ghost: still there
    assert (gb.image.data[old] <= ga.image.data[old] * 0.4 + 1).all() # dimmer than it was
    live = b.image.data > 0
    assert (gb.image.data[live] == b.image.data[live]).all() # what is lit now is not dimmed

def test_persistence_ghost_fades_with_ghost_time():
    sig = tone(2000)
    quiet = (sig * 1e-4).astype(np.complex64)
    a, b = _pst_run([sig, quiet], ghost=0.0)
    old = (a.image.data > 0) & (b.image.data == 0)
    kept = _pst_run([sig, quiet], persistence=0.0)[1].image.data
    gone = _pst_run([sig, quiet], persistence=1e-4)[1].image.data
    assert (kept[old] > 0).all() and (gone[old] == 0).all()

def test_persistence_style_and_width():
    sig = tone(2000)
    vec, = _pst_run([sig], style="vector", x=128)
    dot, = _pst_run([sig], style="dot", x=128)
    assert vec.image.data.shape[1] == dot.image.data.shape[1] == 128
    assert (vec.image.data > 0).sum() >= (dot.image.data > 0).sum()

def test_persistence_scale_does_not_flicker():
    sig = tone(2000)
    f = _pst_run([sig, sig, sig], persistence=5.0)
    assert f[0].image.data.max() == 255 and f[2].image.data.max() == 255
    assert f[2].image.data.dtype == np.uint8

# --- scope --- #
def clean(n, f=1/50, start=0):
    return np.exp(2j*np.pi*f*np.arange(start, start + n)).astype(np.complex64)

def _trace(frame, name):
    return next(t for t in frame.axes[0].traces if t.name == name)

def test_scope_trigger_locks_phase_across_ticks():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, overlay=1)
    grid = np.linspace(-5e-3, 50e-3, 40) # seconds, inside the 64 sample screen
    seen = []
    for i in range(4):
        feed(src, model, clean(400, start=400*i + 7*i)) # blocks need not hold whole periods
        frame = scope.update()
        t = _trace(frame, "i0")
        assert dict(frame.readout)["Trig"] == "triggered"
        assert abs(np.interp(0.0, t.x, t.y)) < 1e-3       # crosses the level at x = 0
        assert np.interp(1e-3, t.x, t.y) > 0               # rising
        seen.append(np.interp(grid, t.x, t.y))
    for s in seen[1:]:
        np.testing.assert_allclose(s, seen[0], atol=1e-3)

def test_scope_axis_is_in_seconds_with_a_trigger_level_line():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, overlay=1, trig_level=0.25, trig_pos=10.0)
    feed(src, model, clean(400))
    ax = scope.update().axes[0]
    assert ax.xfmt == "time" and ax.xlabel == "Time"
    assert ax.xmin == pytest.approx(-6 / 1000) and ax.xmax == pytest.approx(58 / 1000) # 64 samples, 10% before
    level = next(m for m in ax.markers if m.kind == "hline")
    assert (level.y, level.owner, level.edit) == (0.25, "", "trig_level") # dragged, it sets the plot's trigger level
    phase = PLOTS.get("Scope")(src, overlay=1, channel="Phase")
    feed(src, model, clean(400))
    assert not any(m.kind == "hline" for m in phase.update().axes[0].markers) # the level is not in radians

def test_scope_overlay_draws_older_sweeps_faded():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, overlay=4, channel="I")
    feed(src, model, clean(1000))
    frame = scope.update()
    names = [t.name for t in frame.axes[0].traces]
    assert names == ["i3", "i2", "i1", "i0"] # newest drawn last
    assert _trace(frame, "i0").alpha == 1.0 and _trace(frame, "i3").alpha < 1.0

def test_scope_screen_longer_than_a_block_carries_samples():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, time_div="100m") # 1000 samples a screen, blocks are 400
    feed(src, model, clean(400))
    assert dict(scope.update().readout)["Trig"] == "filling"
    for i in range(1, 4):
        feed(src, model, clean(400, start=400*i))
        frame = scope.update()
    assert len(_trace(frame, "i0").y) == 1000
    src.reset() # the position jumped: the carry is gone
    feed(src, model, clean(400))
    assert dict(scope.update().readout)["Trig"] == "filling"

def test_scope_normal_holds_and_single_freezes():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, trig_mode="normal")
    feed(src, model, clean(400))
    first = scope.update()
    feed(src, model, np.full(400, 0.5+0j, np.complex64)) # no crossing
    held = scope.update()
    assert dict(held.readout)["Trig"] == "armed"
    assert held.axes is first.axes

    scope.set("trig_mode", "single")
    feed(src, model, clean(400))
    shot = scope.update()
    assert dict(shot.readout)["Trig"] == "stopped"
    feed(src, model, clean(400, start=123))
    again = scope.update()
    assert again == shot and again is not shot # a copy: the controller stamps what it is handed
    scope.set("trig_level", 0.2) # re-arms
    feed(src, model, clean(400))
    assert scope.update() is not shot

def test_scope_auto_free_runs_without_trigger():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src)
    feed(src, model, np.full(400, 0.5+0j, np.complex64))
    frame = scope.update()
    assert dict(frame.readout)["Trig"] == "auto" and len(_trace(frame, "i0").y) == 64

def test_scope_roll_envelope_is_continuous_across_ticks():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, trig_mode="roll", channel="I", time_div="500m") # 5000 samples, 10 per column
    for i in range(10):
        feed(src, model, np.arange(400*i, 400*(i+1)).astype(np.complex64))
        frame = scope.update()
    y = _trace(frame, "i").y
    mins, maxs = y[0::2], y[1::2]
    assert len(mins) == 400
    np.testing.assert_array_equal(np.diff(mins), 10)
    np.testing.assert_array_equal(maxs - mins, 9)
    assert frame.axes[0].xmax == 0.0 and _trace(frame, "i").x[-1] <= 0.0

def test_scope_roll_fine_timebase_draws_samples():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, trig_mode="roll")
    feed(src, model, clean(400))
    t = _trace(scope.update(), "i")
    assert len(t.y) == 64 and t.x[-1] == 0.0

def test_scope_time_parsing():
    from pyspecan.plots.settings import parse_time
    assert parse_time("10u") == pytest.approx(1e-5)
    assert parse_time("2ms") == pytest.approx(2e-3)
    assert parse_time("auto") == 0.0 and parse_time("") == 0.0
    scope = PLOTS.get("Scope")(Source(FakeModel()))
    with pytest.raises(ValueError):
        scope.set("time_div", "fast")

def test_scope_roll_block_longer_than_the_screen():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    scope = PLOTS.get("Scope")(src, trig_mode="roll", channel="I", time_div="500m") # 500 columns of 10 samples
    feed(src, model, np.arange(7003).astype(np.complex64))       # 700 columns, 3 samples left over
    scope.update()
    feed(src, model, np.arange(7003, 7210).astype(np.complex64)) # completes 21 more
    y = _trace(scope.update(), "i").y
    mins = y[0::2]
    assert len(mins) == 500 and mins[-1] == 7200
    np.testing.assert_array_equal(np.diff(mins), 10)

# --- settings hierarchy and links --- #
def _linked(*names, **kw):
    model = FakeModel(nfft=1024)
    src = Source(model)
    plots = PlotSet(src, globals=kw)
    ids = [plots.add(n) for n in names]
    return model, src, plots, ids

def test_fields_carry_group_scope_and_advanced():
    psd = PLOTS.get("PSD")(Source(FakeModel()))
    fields = {f["key"]: f for f in psd.fields()}
    assert fields["ref_level"]["group"] == "Level" and fields["ref_level"]["scope"] == "link"
    assert fields["avg"]["scope"] == "plot" and fields["detector"]["advanced"]
    assert "cal_db" not in fields # global now
    assert all("group" in f for name, cls in PLOTS.items() for f in cls(Source(FakeModel())).fields())

def test_link_shares_link_settings_only():
    _, _, plots, (a, b) = _linked("PSD", "Spectrogram")
    plots.set(b, "vbw", 3)
    lid = plots.link(a, b)
    assert plots.get(a).vbw == 3 and plots.get(a).link is plots.get(b).link
    for key, value in (("ref_level", "-20"), ("scale_div", 5), ("window", "hanning"), ("unit", "dBFS")):
        plots.set(a, key, value)
        assert getattr(plots.get(b), key) == getattr(plots.get(a), key)
    plots.set(a, "t2_mode", "blank") # plot scope stays per plot
    assert plots.get(a).t2_mode == "blank"
    d = plots.describe()
    assert d["links"] == {lid: [b, a]} and d["plots"][a]["link"] == lid
    assert b in d["plots"][a]["linkable"]

def test_link_change_resets_every_member():
    model, src, plots, (a, b) = _linked("PSD", "Spectrogram")
    plots.link(a, b)
    feed(src, model, tone(4096))
    plots.update()
    assert plots.get(a).trace_data(1) is not None
    plots.set(b, "window", "hanning") # reset flagged, set on the other plot
    assert plots.get(a).trace_data(1) is None

def test_linked_auto_ref_level_resolves_once():
    model, src, plots, (a, b) = _linked("PSD", "RT Spectrogram")
    plots.link(a, b)
    feed(src, model, tone(4096))
    frames = plots.update()
    link = plots.get(a).link
    assert link.auto is not None
    assert frames[a].axes[0].ymax == link.auto
    held = link.auto
    assert plots.get(b).resolve_ref(np.array([held - 50.0])) == held # does not re-resolve lower
    assert plots.get(b).resolve_ref(np.array([held + 5.0])) == link.auto > held + 5.0 # a peak over the top raises it for both
    plots.set(b, "ref_level", "auto")
    assert link.auto is None

def test_unlink_keeps_values_and_splits_markers():
    model, src, plots, (a, b, c) = _linked("PSD", "Spectrogram", "Persistence")
    plots.get(a).markers.add("peak")
    plots.get(b).markers.add("point")
    plots.link(a, b)
    plots.link(c, a) # joins the existing link
    assert plots.get(a).markers is plots.get(b).markers is plots.get(c).markers
    assert sorted(plots.get(a).markers.items) == ["M1", "M2"]
    plots.set(c, "scale_div", 7)
    plots.unlink(c)
    assert plots.get(c).link is None and plots.get(c).scale_div == 7
    assert plots.get(c).markers is not plots.get(a).markers and len(plots.get(c).markers) == 2
    plots.set(c, "scale_div", 3)
    assert plots.get(a).scale_div == 7
    plots.remove(b) # the last member keeps the link's markers
    assert plots.get(a).link is None and not plots.links and len(plots.get(a).markers) == 2

def test_shared_markers_draw_on_every_member():
    model, src, plots, (a, b) = _linked("PSD", "Spectrogram", unit="dBFS", vbw=0)
    plots.link(b, a)
    plots.get(a).markers.add("peak")
    feed(src, model, _two_tones(4096))
    frames = plots.update()
    assert frames[a].table is not None and frames[b].table is not None
    assert frames[b].axes[0].markers[0].kind == "vline"

def test_link_needs_the_same_domain():
    _, _, plots, (a, f, s) = _linked("PSD", "FFT", "Scope")
    for other in (f, s):
        with pytest.raises(ValueError):
            plots.link(a, other)
    with pytest.raises(ValueError):
        plots.link(a, a)
    assert plots.linkable(f) == []

def test_retype_keeps_link_when_it_can():
    _, _, plots, (a, b) = _linked("PSD", "Spectrogram")
    plots.link(a, b)
    plots.retype(a, "Persistence")
    assert plots.get(a).link is plots.get(b).link is not None
    plots.retype(a, "FFT")
    assert plots.get(a).link is None and plots.get(b).link is None

def test_retype_keeps_markers():
    _, _, plots, (a,) = _linked("PSD")
    plots.get(a).markers.add("point", freq="100")
    plots.get(a).markers.add("channel")
    plots.retype(a, "Spectrogram")
    assert list(plots.get(a).markers.items) == ["M1", "M2"]
    assert plots.get(a).markers.add("peak") == "M3"
    plots.retype(a, "FFT")
    assert not plots.get(a).MARKERS

def test_retype_of_a_linked_plot_does_not_duplicate_markers():
    _, _, plots, (a, b) = _linked("PSD", "Spectrogram")
    plots.link(a, b)
    plots.get(a).markers.add("point", freq="100")
    plots.retype(a, "Persistence")
    assert plots.get(a).link is plots.get(b).link
    assert list(plots.get(a).markers.items) == ["M1"]

def test_global_cal_reaches_every_plot():
    model, src, plots, (a, b) = _linked("PSD", "Power vs Time", unit="dBm", cal_db=-10)
    assert plots.globals["cal_db"] == -10 and plots.get(a).cal_db == -10
    plots.set_global("cal_db", 5)
    assert plots.get(a).cal_db == 5 and plots.get(b).cal_db == 5
    plots.set(a, "ext_gain", 3) # a plot's set of a global key also reaches all
    assert plots.get(b).ext_gain == 3
    got = plots.describe()["globals"]["settings"]
    assert {k: got[k] for k in ("cal_db", "ext_gain")} == {"cal_db": 5.0, "ext_gain": 3.0} # (and the DSP globals with rpps)
    with pytest.raises(ValueError):
        plots.set_global("vbw", 1)

class _Calibrated:
    def __init__(self, cal):
        self.cal = cal
    def level_calibration(self):
        return self.cal

def _tone_level(plots, src, pid):
    n = src.model.nfft
    src.model.samples = np.exp(2j * np.pi * 100 * np.arange(n * 4) / n).astype(np.complex64)
    src.tick()
    return float(plots.get(pid).psd_rows(smooth=False, last=True).max())

def test_radio_level_calibration_beats_cal_db_unless_manual():
    model, src, plots, (a,) = _linked("PSD", cal_db=-10)
    plots.set(a, "unit", "dBm")
    model.sink = _Calibrated({"offset": -30.0, "accuracy": 0.5, "max_input_dbm": None})
    assert _tone_level(plots, src, a) == pytest.approx(-30, abs=0.1) # its offset, not cal_db
    plots.set_global("cal_source", "manual")
    assert _tone_level(plots, src, a) == pytest.approx(-10, abs=0.1)
    plots.set_global("cal_source", "auto")
    model.sink = _Calibrated(None) # nothing known: the manual value again
    assert _tone_level(plots, src, a) == pytest.approx(-10, abs=0.1)
    model.sink = _Calibrated({"offset": -20.0, "accuracy": None, "max_input_dbm": None})
    assert _tone_level(plots, src, a) == pytest.approx(-20, abs=0.1) # follows a change a tick later

def test_sink_level_calibration_reads_pysdrlib_context():
    from types import SimpleNamespace as NS

    from pyspecan.model.sink.sink import Sink
    class Dev:
        caps = NS(station={"max_input_dbm": -10})
        def get_rx_context(self, channel=0):
            return NS(antenna_level_offset=-42.0, level_accuracy=0.3)
    class S(Sink):
        __slots__ = ("dev",)
    sink = S.__new__(S)
    sink.dev = Dev()
    assert sink.level_calibration() == {"offset": -42.0, "accuracy": 0.3, "max_input_dbm": -10}
    sink.dev = None
    assert sink.level_calibration() is None

def test_cal_db_still_a_cli_flag():
    import argparse

    from pyspecan.plots import args_plots, global_kwargs
    parser = argparse.ArgumentParser()
    args_plots(parser)
    kw = vars(parser.parse_args(["--cal_db", "-7"]))
    assert global_kwargs(kw) == {"cal_db": -7.0}
    with pytest.raises(SystemExit): # per plot settings go in --plot / --layout now
        parser.parse_args(["--vbw", "2"])

# --- extensions --- #
class FakeEntryPoint:
    def __init__(self, name, load):
        self.name, self.value, self._load = name, f"fake:{name}", load
    def load(self):
        return self._load()

@pytest.fixture
def extensions(monkeypatch):
    """Run plots.load_extensions over fake entry points, unregister what they added afterwards"""
    import pyspecan.plots as plots
    from pyspecan.plots.markers import MARKER_KINDS
    before = (set(PLOTS.names()), set(MARKER_KINDS.names()))
    monkeypatch.delenv("PYSPECAN_NO_EXTENSIONS", raising=False)
    def run(*eps):
        monkeypatch.setattr(plots.metadata, "entry_points", lambda group: list(eps) if group == plots.EXTENSION_GROUP else [])
        monkeypatch.setattr(plots, "_extensions_loaded", False)
        return plots.load_extensions()
    yield run
    for name in set(PLOTS.names()) - before[0]:
        PLOTS.unregister(name)
    for name in set(MARKER_KINDS.names()) - before[1]:
        MARKER_KINDS.unregister(name)

def _register_ext():
    from pyspecan.plots import LINE, Frame, MarkerKind, Plot, marker_kind, plot
    @plot("ExtTest")
    class ExtTest(Plot):
        FEATURES = frozenset({LINE})
        def render(self):
            return Frame()
    @marker_kind("ext")
    class Ext(MarkerKind):
        pass

def test_extension_registers_plot_and_marker(extensions):
    from pyspecan.plots import layout
    from pyspecan.plots.markers import MARKER_KINDS
    assert extensions(FakeEntryPoint("ext", _register_ext)) == ["ext"]
    assert PLOTS.names()[-1] == "ExtTest"  # after the built in plots
    assert "ExtTest" in available({"line"}) and "ext" in MARKER_KINDS
    layout.validate(layout.parse_inline(["ext_test"]))

def test_extension_failures_warn_and_continue(extensions, caplog):
    def broken():
        raise ImportError("no module named nope")
    def clash():
        from pyspecan.plots import Plot, plot
        plot("PSD")(type("Clash", (Plot,), {}))
    psd = PLOTS.get("PSD")
    with caplog.at_level("WARNING", logger="pyspecan.plots"):
        loaded = extensions(FakeEntryPoint("a_broken", broken), FakeEntryPoint("b_clash", clash),
                            FakeEntryPoint("c_ok", _register_ext))
    assert loaded == ["c_ok"] and "ExtTest" in PLOTS
    assert PLOTS.get("PSD") is psd
    assert "a_broken" in caplog.text and "b_clash" in caplog.text and "already registered" in caplog.text

def test_extensions_disabled(extensions, monkeypatch):
    monkeypatch.setenv("PYSPECAN_NO_EXTENSIONS", "1")
    assert extensions(FakeEntryPoint("ext", _register_ext)) == [] and "ExtTest" not in PLOTS

def test_missing_extension_hint():
    from pyspecan.plots import layout
    with pytest.raises(ValueError, match="need their package installed"):
        layout.validate(layout.parse_inline(["NotInstalled"]))
    with pytest.raises(ValueError, match="unknown marker kind 'nope'.*need their package installed"):
        layout.validate(layout.parse_inline(["PSD marker=nope"]))

def test_frame_dict_carries_level_lines_box_bands_and_time_axes():
    from pyspecan.plots.frame import Axis, Band, Frame, Marker, Trace, fmt_time
    ax = Axis(xmin=0, xmax=1e-3, xfmt="time", markers=[Marker(0, 0.5, "T", kind="hline", edit="trig_level")],
              bands=[Band(1, 2), Band(1, 2, ylo=-3, yhi=None)])
    d = json.loads(json.dumps(Frame([ax]).to_dict()))["axes"][0]
    assert d["xfmt"] == "time" and d["markers"][0]["kind"] == "hline" and d["markers"][0]["owner"] == ""
    assert (d["bands"][0]["ylo"], d["bands"][0]["yhi"]) == (None, None) and (d["bands"][1]["ylo"], d["bands"][1]["yhi"]) == (-3.0, None)
    scope = Axis(xmin=-1e-5, xmax=1e-5, traces=[Trace(np.zeros(3), np.array([-1e-5, 1.23e-7, 1e-5]))])
    assert Frame([scope]).to_dict()["axes"][0]["traces"][0]["x"][1] == pytest.approx(1.23e-7) # x keeps its precision relative to the span
    assert fmt_time(2.5e-4, 1e-3) == "0.25 ms" and fmt_time(2.5e-4) == "250 µs" and fmt_time(2.0) == "2 s"

# --- mouse drags (plots/drag.py, what tk uses) --- #
def _drag_axis():
    from pyspecan.plots.frame import Axis, Band, Marker
    return Axis(xmin=0, xmax=1000, ymin=-100, ymax=0, traces=[],
                markers=[Marker(100.0, -20.0, "M1", owner="M1", edit="freq"), Marker(900.0, -20.0, "M3", owner="M3")],
                bands=[Band(400.0, 600.0, owner="M2", edit=("freq", "bw")), Band(700.0, 800.0, owner="M4")])

def test_hit_test_finds_markers_edges_and_bodies():
    from pyspecan.plots.drag import hit_test
    ax, px, py = _drag_axis(), (lambda x: x), (lambda y: -y) # 1 px per Hz, 1 px per dB
    m = hit_test(ax, 0, px, 103, 20, py)
    assert (m.mode, m.owner, m.edit) == ("marker", "M1", "freq")
    assert hit_test(ax, 0, px, 103, 80, py) is None # far below the triangle
    assert hit_test(ax, 0, px, 103) is not None     # no levels: only the frequency counts
    assert hit_test(ax, 0, px, 398).mode == "left" and hit_test(ax, 0, px, 604).mode == "right"
    body = hit_test(ax, 0, px, 500)
    assert (body.mode, body.owner, body.edit) == ("move", "M2", ("freq", "bw"))
    assert hit_test(ax, 0, px, 900, 20, py) is None and hit_test(ax, 0, px, 750) is None # not editable
    assert hit_test(ax, 0, px, 300) is None

def test_drag_preview_and_commit():
    from pyspecan.plots.drag import Drag, commit, hit_test, preview
    ax = _drag_axis()
    d = hit_test(ax, 0, lambda x: x, 604)
    d.start = 604
    d.to(700.0, 96)
    shown = preview(ax, d, 0)
    assert (shown.bands[0].lo, shown.bands[0].hi) == (400.0, 700.0) and ax.bands[0].hi == 600.0
    assert preview(ax, d, 1) is ax
    assert commit("off", d, True) == ("set", "M2", {"freq": "550.0", "bw": "300.0"})
    d = hit_test(ax, 0, lambda x: x, 500)
    d.start = 500
    d.to(450.0, -50)
    assert commit("channel", d, True) == ("set", "M2", {"freq": "450.0", "bw": "200.0"})
    d = hit_test(ax, 0, lambda x: x, 100)
    d.start = 100
    d.to(150.0, 50)
    assert preview(ax, d, 0).markers[0].x == 150.0
    assert commit("channel", d, True) == ("set", "M1", {"freq": "150.0"})
    still = hit_test(ax, 0, lambda x: x, 100)
    assert commit("channel", still, False) is None # a plain click on a marker
    new = Drag(0, "new", 200.0, 200.0, start=200.0)
    new.to(300.0, 100)
    assert preview(ax, new, 0).bands[-1].lo == 200.0
    assert commit("channel", new, True) == ("add", "channel", {"freq": "250.0", "bw": "100.0"})
    assert commit("obw", new, True) == ("add", "obw", {"freq": "250.0", "span": "100.0"})
    assert commit("point", new, True) is None and commit("channel", new, False) is None
    assert commit("point", Drag(0, "new", 200.0, 200.0), False) == ("add", "point", {"freq": "200.0"})
    assert commit("off", new, True) is None

def test_level_lines_drag_along_y_and_plot_marks_set_plot_settings():
    from pyspecan.plots.drag import Drag, commit, hit_test, preview, settled
    from pyspecan.plots.frame import Axis, Marker
    ax = Axis(xmin=0, xmax=1000, ymin=-1, ymax=1, markers=[Marker(0.0, kind="vline"), Marker(0.0, 0.2, "T", kind="hline", edit="trig_level"),
                                                         Marker(0.0, -0.5, "M1 thr", kind="hline", owner="M1", edit="threshold")])
    px, level = (lambda x: x), (lambda y: 100 - 100 * y) # 100 px per unit, y up
    assert hit_test(ax, 0, px, 500, 87, None, level) is None and hit_test(ax, 0, px, 500, 70) is None # off the line / no levels
    d = hit_test(ax, 0, px, 500, 78, None, level)
    assert (d.mode, d.owner, d.edit, d.lo) == ("level", "", "trig_level", 0.2)
    d.start = 0.2
    d.to(123.0, -30, 0.5)
    shown = preview(ax, d, 0)
    assert shown.markers[1].y == 0.5 and shown.markers[2].y == -0.5 and ax.markers[1].y == 0.2
    assert settled(shown, d) and not settled(ax, d)
    assert commit("channel", d, False) == ("plot", "", {"trig_level": "0.5"}) # narrow in x, still a drag
    thr = hit_test(ax, 0, px, 10, 151, None, level)
    thr.to(0.0, 20, -0.25)
    assert commit("off", thr, True) == ("set", "M1", {"threshold": "-0.25"})
    still = Drag(0, "level", 0.2, 0.2, "", "trig_level")
    assert commit("off", still, True) is None

def test_bands_with_a_y_span_are_hit_inside_it():
    from pyspecan.plots.drag import hit_test
    from pyspecan.plots.frame import Axis, Band
    ax = Axis(xmin=0, xmax=1000, ymin=-100, ymax=0, bands=[Band(400.0, 600.0, owner="M2", edit=("freq", "bw"), ylo=-60.0, yhi=-20.0),
                                                           Band(700.0, 800.0, owner="M3", edit=("freq", "bw"), ylo=-50.0)])
    px, level = (lambda x: x), (lambda y: -y) # 1 px per dB, pixels grow downwards
    assert hit_test(ax, 0, px, 500, 40, None, level).mode == "move"
    assert hit_test(ax, 0, px, 500, 10, None, level) is None and hit_test(ax, 0, px, 500, 90, None, level) is None
    assert hit_test(ax, 0, px, 500).mode == "move" # no levels: x only
    assert hit_test(ax, 0, px, 750, 90, None, level) is None and hit_test(ax, 0, px, 750, 5, None, level).mode == "move" # up to the top

# --- 3d spectrogram, frequency vs time, occupancy, iq density --- #
def test_3d_spectrogram_keeps_rows_newest_in_front():
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("3D Spectrogram")(src, max_count=4, points=64)
    p.markers.add("channel", freq="100", bw="50")
    for i in range(6):
        feed(src, model, _two_tones(1024, nfft=256, seed=i))
        f = p.update()
    ax = f.axes[0]
    assert ax.projection == "3d" and (ax.ymin, ax.ymax) == (0, 3) and p.FEATURES == {"line", "3d"}
    assert [t.name for t in ax.traces] == ["r3", "r2", "r1", "r0"] # oldest at the back drawn first
    assert all(len(t.x) == len(t.y) == len(t.z) == 64 and set(t.y) == {float(t.name[1:])} for t in ax.traces)
    assert all(ax.zmin <= t.z.min() and t.z.max() <= ax.zmax for t in ax.traces) # clipped to the level range
    newest = ax.traces[-1]
    assert abs(newest.x[int(np.argmax(newest.z))] - 100) < 1000 / 64 # the strong tone, at its frequency
    assert [(b.lo, b.hi) for b in ax.bands if b.label == "M1"] == [(75.0, 125.0)] and f.table is not None # on the floor
    p.set("framing", "rt")
    feed(src, model, _two_tones(1024, nfft=256))
    assert len(p.update().axes[0].traces) == 1 # a reset

def test_frequency_vs_time_tracks_a_tone_and_fm():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    p = PLOTS.get("Frequency vs Time")(src, count=500)
    feed(src, model, clean(2000, f=0.1)) # 100 Hz
    f = p.update()
    ax = f.axes[0]
    assert ax.xfmt == "time" and ax.yfmt == "freq" and (ax.ymin, ax.ymax) == (-500.0, 500.0)
    np.testing.assert_allclose(ax.traces[0].y, 100.0, atol=1e-3)
    assert dict(f.readout)["Mean"] == "100 Hz"
    t = np.arange(4000) / 1000
    fm = np.exp(2j*np.pi*np.cumsum(50*np.sin(2*np.pi*5*t)) / 1000).astype(np.complex64) # 50 Hz deviation
    p.set("fspan", "200")
    p.set("count", 4000)
    feed(src, model, fm)
    f = p.update()
    assert (f.axes[0].ymin, f.axes[0].ymax) == (-100.0, 100.0)
    assert dict(f.readout)["Deviation"].startswith("50") or dict(f.readout)["Deviation"].startswith("49.9")
    assert len(f.axes[0].traces[0].y) <= 1000 # drawn as an envelope

def test_occupancy_counts_bins_above_the_threshold():
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("Occupancy")(src, points=0)
    for i in range(3):
        feed(src, model, _two_tones(4096, nfft=256, seed=i))
        f = p.update()
    live, occ = f.axes
    level = live.markers[0]
    assert (level.kind, level.owner, level.edit, level.y) == ("hline", "", "threshold", p.thr) # drag it to set the threshold
    freqs = p.bin_freqs(256)
    pct = occ.traces[0].y
    assert pct[np.argmin(np.abs(freqs - 100))] == 100.0 and pct[np.argmin(np.abs(freqs - 400))] < 10.0 # tone vs noise
    assert dict(f.readout)["Frames"] == str(p.frames) and p.frames > 3
    p.set("threshold", "200") # above everything: nothing is occupied, the counts restart
    feed(src, model, _two_tones(4096, nfft=256))
    f = p.update()
    assert f.axes[1].traces[0].y.max() == 0.0 and f.axes[0].markers[0].y == 200.0

def test_iq_density_puts_symbols_in_their_quadrants():
    model = FakeModel(nfft=64)
    src = Source(model)
    p = PLOTS.get("IQ Density")(src, bins=32, decay=0.0)
    rng = np.random.default_rng(0)
    sym = ((rng.integers(0, 2, 4000) * 2 - 1) + 1j * (rng.integers(0, 2, 4000) * 2 - 1)) / np.sqrt(2)
    feed(src, model, (sym + 0.02 * rng.standard_normal(4000)).astype(np.complex64))
    f = p.update()
    ax = f.axes[0]
    img = ax.image.data
    assert img.shape == (32, 32) and img.dtype == np.uint8 and ax.square and ax.xmin == -ax.xmax
    quads = [img[:16, 16:], img[:16, :16], img[16:, :16], img[16:, 16:]] # +I+Q (top right), -I+Q, -I-Q, +I-Q
    assert all(q.max() > 200 for q in quads) and img.max() == 255
    assert img[14:18, 14:18].max() == 0 # nothing at the origin
    one = np.full(4000, (1 + 1j) / np.sqrt(2), dtype=np.complex64) # only the top right symbol
    feed(src, model, one)
    img = p.update().axes[0].image.data
    assert img[:16, 16:].max() == 255 and img[16:, :16].max() == 0 # decay 0: only the latest block

# --- measurement markers: peak table, harmonics, TOI, limit --- #
def _tones_psd(**markers):
    fs, n = 1000.0, 8192
    t = np.arange(n) / fs
    # tones at 100 / 120 Hz, their third order products at 80 / 140 Hz (-40 dBc), a 200 Hz tone at -30 dBc
    x = (np.exp(2j*np.pi*100*t) + np.exp(2j*np.pi*120*t) + 0.01*(np.exp(2j*np.pi*80*t) + np.exp(2j*np.pi*140*t))
         + 0.0316*np.exp(2j*np.pi*200*t) + 1e-4*np.random.default_rng(0).standard_normal(n)).astype(np.complex64)
    model = FakeModel(fs=fs, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, window="flattop")
    for kind, params in markers.items():
        p.markers.add(kind, **params)
    feed(src, model, x)
    return p.update()

def _rows(frame, mid):
    out, cur = {}, None
    for r in frame.table.rows:
        cur = r.id or cur
        if cur == mid:
            out.setdefault(mid, []).append(r.cells[2:])
    return out[mid]

def test_peak_table_lists_the_strongest():
    f = _tones_psd(peaks={"count": 5})
    rows = _rows(f, "M1")
    freqs = sorted(round(float(r[0].split()[1])) for r in rows)
    assert freqs == [80, 100, 120, 140, 200]
    assert len([m for m in f.axes[0].markers if m.label.startswith("M1.")]) == 5

def test_toi_from_two_tones_and_their_products():
    f = _tones_psd(toi={})
    rows = _rows(f, "M1")
    toi = [r for r in rows if r[0] == "TOI"][0][1]
    assert abs(float(toi.split()[0]) - 20.0) < 0.5 # tones at 0 dBFS, IM3 at -40 dBc: 0 + 40 / 2

def test_harmonics_of_a_given_fundamental():
    f = _tones_psd(harmonics={"freq": "100", "count": 3})
    rows = {r[0].split()[0]: r[1] for r in _rows(f, "M1")}
    assert abs(float(rows["H2"].split()[0]) + 30.0) < 0.5 # 200 Hz at -30 dBc
    assert "THD" in rows and float(rows["THD"].split("%")[0]) > 3.0

def test_limit_line_pass_fail_and_drag():
    ok = _tones_psd(limit={"level": -20.0, "freq": "200", "span": "50"})
    assert _rows(ok, "M1")[0][1].startswith("PASS, 10")
    bad = _tones_psd(limit={"level": -35.0, "freq": "200", "span": "50"})
    verdict = _rows(bad, "M1")[0][1]
    assert verdict.startswith("FAIL by") and abs(float(verdict.split()[2]) - 5.0) < 0.2
    line = next(m for m in bad.axes[0].markers if m.kind == "hline")
    assert (line.owner, line.edit, line.y) == ("M1", "level", -35.0) # drag it to move the limit
    low = _tones_psd(limit={"level": -10.0, "side": "lower", "freq": "100", "span": "4"})
    assert _rows(low, "M1")[0][1].startswith("PASS")

# --- phase noise, analog demod --- #
def test_phase_noise_follows_a_random_walk_phase():
    fs, n, sig = 1e6, 65536, 2e-3
    model = FakeModel(fs=fs, nfft=4096)
    src = Source(model)
    p = PLOTS.get("Phase Noise")(src, pn_nfft=16384, avg_count=200)
    rng = np.random.default_rng(0)
    ph = 0.0
    for i in range(8):
        pn = ph + np.cumsum(rng.standard_normal(n)) * sig
        ph = pn[-1]
        t = (np.arange(n) + i * n) / fs
        feed(src, model, np.exp(1j * (2*np.pi*100e3*t + pn)).astype(np.complex64))
        f = p.update()
    ax = f.axes[0]
    assert ax.xlog and ax.xfmt == "freq" and ax.xmin > 0
    for off in (1e3, 1e4, 1e5): # L(f) of a random walk phase: sig^2 / fs / (2 sin(pi f / fs))^2
        theory = 10 * np.log10(sig**2 / fs / (2 * np.sin(np.pi * off / fs))**2)
        assert abs(np.interp(off, ax.traces[0].x, ax.traces[0].y) - theory) < 1.5, off
    r = dict(f.readout)
    assert abs(float(r["Carrier"].split()[0]) - 100) < 0.1 and "° rms" in r["Integrated"]

@pytest.mark.skipif(not HAVE_RPPS, reason="Analog Demod is on rpps (pyspecan[dsp])")
@pytest.mark.parametrize("demod, check", [
    ("FM", lambda r: r["Deviation"].startswith("5") and r["Mod freq"] == "1 kHz" and float(r["SINAD"].split()[0]) > 30),
    ("PM", lambda r: abs(float(r["Deviation"].split()[0]) - 2.0) < 0.1 and r["Mod freq"] == "1 kHz"),
    ("AM", lambda r: r["Mod freq"] == "1 kHz" and r["Depth"] == "50.0%"),
    ("USB", lambda r: abs(float(r["Mod freq"].split()[0]) * {"Hz": 1, "kHz": 1e3}[r["Mod freq"].split()[1]] - 1e3) < 5 and "Power" in r), # coarse: 7.5 kHz audio
])
def test_analog_demod(demod, check):
    fs, n = 1e6, 50000
    t = np.arange(n) / fs
    m = np.sin(2 * np.pi * 1e3 * t)
    if demod == "FM":
        x = np.exp(1j * (2*np.pi*100e3*t + 5e3 / 1e3 * (1 - np.cos(2*np.pi*1e3*t)))) # 5 kHz deviation
    elif demod == "PM":
        x = np.exp(1j * (2*np.pi*100e3*t + 2.0 * m)) # 2 rad
    elif demod == "USB":
        x = np.exp(2j*np.pi*101e3*t) + 1e-6 * np.exp(2j*np.pi*100e3*t) # a 1 kHz tone above a (suppressed) carrier
    else:
        x = (1 + 0.5 * m) * np.exp(2j*np.pi*100e3*t) # 50 %
    model = FakeModel(fs=fs, nfft=4096)
    src = Source(model)
    kw = {"carrier": "100k", "demod_bw": "3k"} if demod == "USB" else {"demod_bw": "50k"}
    p = PLOTS.get("Analog Demod")(src, mode=demod, **kw)
    feed(src, model, x.astype(np.complex64))
    f = p.update()
    r = dict(f.readout)
    assert r["Carrier"] == "100 kHz" and check(r), r
    assert f.axes[0].xfmt == "time" and f.axes[1].xfmt == "freq"

# --- the peak marker: lands on the highest, stays, steps with next / prev / left / right --- #
def _three_tones(shift=0.0):
    fs, n = 1000.0, 8192
    t = np.arange(n) / fs
    x = (np.exp(2j*np.pi*(100 + shift)*t) + 0.3*np.exp(2j*np.pi*-200*t) + 0.1*np.exp(2j*np.pi*300*t)
         + 1e-3*np.random.default_rng(0).standard_normal(n))
    return x.astype(np.complex64)

def test_peak_marker_stays_and_steps():
    model = FakeModel(nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0)
    mid = p.markers.add("peak", threshold="-60")
    feed(src, model, _three_tones())
    def at():
        f = p.update()
        return round(next(m.x for m in f.axes[0].markers if m.label == mid))
    act = lambda a: p.marker_action(mid, a)
    assert at() == 100 # the highest
    act("next")
    assert at() == -200
    act("next")
    assert at() == 300
    with pytest.raises(ValueError, match="no peak lower"):
        act("next") # the threshold keeps it off the noise
    act("prev")
    assert at() == -200
    act("right")
    assert at() == 100 # the nearest peak above in frequency
    act("left")
    assert at() == -200
    feed(src, model, _three_tones(shift=60.0)) # the tone it is not on moves, and it stays put
    assert at() == -200
    p.markers.set(mid, "freq", "")
    assert at() == 160 # blank: lands on the highest again
    feed(src, model, _three_tones(shift=20.0))
    assert at() == 160 # and stays there
    p.markers.set(mid, "track", True)
    assert at() == 120 # tracking follows it
    assert p.markers.describe()[0]["actions"] == ["prev", "next", "left", "right", "to center", "to ref"]
    with pytest.raises(ValueError, match="no action"):
        p.marker_action(p.markers.add("point", freq="0"), "next")

def test_peak_marker_is_dragged_by_frequency():
    model = FakeModel(nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src)
    p.markers.add("peak")
    feed(src, model, _three_tones())
    m = p.update().axes[0].markers[0]
    assert (m.owner, m.edit) == ("M1", "freq")

def test_surface_spectrogram_frame():
    from pyspecan.plots.frame import Frame
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("Surface Spectrogram")(src, max_count=8, points=64)
    p.markers.add("channel", freq="100", bw="50")
    for i in range(10):
        feed(src, model, _two_tones(1024, nfft=256, seed=i))
        f = p.update()
    ax = f.axes[0]
    assert ax.projection == "3d" and ax.surface is not None and ax.surface.data.shape == (8, 64) and ax.surface.data.dtype == np.uint8
    assert (ax.ymin, ax.ymax) == (0, 7) and ax.zmin < ax.zmax
    col = int(round((100 - ax.xmin) / (ax.xmax - ax.xmin) * 63))
    row = ax.surface.data[0].astype(int)
    assert row[col - 1:col + 2].max() > np.median(row) + 60 # the strong tone stands up, in the newest row (in front)
    assert [(b.lo, b.hi, b.ylo, b.yhi) for b in ax.bands if b.label == "M1"] == [(75.0, 125.0, None, None)] # on the floor
    d = Frame([ax]).to_dict()["axes"][0]["surface"]
    assert (d["rows"], d["cols"]) == (8, 64) and isinstance(d["data"], str)

# --- reference traces and trace math --- #
def test_reference_trace_and_trace_math():
    model = FakeModel(nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, points=0, math="live - ref")
    assert p.ACTIONS == ("store ref", "clear ref", "store noise", "clear noise", "store flat", "clear flat")
    with pytest.raises(ValueError, match="nothing to store"):
        p.act("store ref")
    feed(src, model, _two_tones(4096))
    f = p.update()
    assert len(f.axes) == 1 and dict(f.readout)["Trace math"].startswith("store") # nothing to subtract yet
    p.act("store ref")
    feed(src, model, (_two_tones(4096) * 2).astype(np.complex64)) # 6 dB up everywhere
    f = p.update()
    assert [t.name for t in f.axes[0].traces][0] == "ref" and len(f.axes) == 2
    diff = f.axes[1].traces[0].y
    np.testing.assert_allclose(diff, 20 * np.log10(2), atol=0.05)
    assert dict(f.readout)["live - ref"].startswith("mean +6.02")
    p.set("ref_show", False)
    assert "ref" not in [t.name for t in p.update().axes[0].traces] and len(p.update().axes) == 2 # hidden, math still on
    p.set("unit", "dB/Hz") # another unit: the reference no longer compares
    feed(src, model, _two_tones(4096))
    assert len(p.update().axes) == 1
    p.set("unit", "dBFS")
    feed(src, model, _two_tones(4096))
    p.update()
    p.act("store ref")
    p.act("clear ref")
    assert len(p.update().axes) == 1

def test_reference_survives_an_fft_size_change():
    model = FakeModel(nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, points=0, math="live - ref", window="flattop")
    feed(src, model, _two_tones(4096))
    p.update()
    p.act("store ref")
    model.nfft = 2048 # finer bins: the reference is interpolated onto them
    p.reset()
    feed(src, model, _two_tones(8192))
    f = p.update()
    d = f.axes[1].traces[0]
    on = int(np.argmin(np.abs(d.x - 100))) # on the tone's peak both read its level (its skirts and the floor follow the RBW)
    assert abs(d.y[on]) < 0.5

# --- wavelet scalogram --- #
def test_scalogram_places_tones_in_time_and_frequency():
    fs, n = 1e6, 16384
    t = np.arange(n) / fs
    x = np.where(t < t[-1] / 2, np.exp(2j*np.pi*20e3*t), np.exp(2j*np.pi*-200e3*t)) # 20 kHz, then -200 kHz
    model = FakeModel(fs=fs, nfft=1024)
    src = Source(model)
    feed(src, model, (x + 1e-3 * np.random.default_rng(0).standard_normal(n)).astype(np.complex64))
    def peak(side, col):
        ax = PLOTS.get("Scalogram")(src, side=side).update().axes[0]
        img = ax.image.data.astype(float)
        rows = img.shape[0]
        f = 10 ** (ax.ymax - (np.arange(rows) + 0.5) / rows * (ax.ymax - ax.ymin))
        return f[np.argmax(img[:, col])], img[:, col].max()
    f1, _ = peak("upper", 128)
    assert abs(f1 / 20e3 - 1) < 0.06 # 20 kHz in the first half
    f2, _ = peak("lower", 384)
    assert abs(f2 / 200e3 - 1) < 0.06 # -200 kHz (below the tuned frequency) in the second half
    _, low = peak("upper", 384)
    assert low < 200 # nothing above the tuned frequency then
    ax = PLOTS.get("Scalogram")(src).update().axes[0]
    assert ax.yfmt == "logfreq" and ax.xfmt == "time" and ax.image.data.shape == (128, 512)

def test_plot_actions_through_the_controller():
    from pyspecan.plots.base import Plot
    assert Plot.ACTIONS == ()


# --- what the plot picker tells about each plot --- #
def test_every_plot_says_what_it_does():
    from pyspecan.plots.base import CATEGORIES
    for name in PLOTS.names():
        cls = PLOTS.get(name)
        a = cls.about()
        assert cls.CATEGORY in CATEGORIES and cls.CATEGORY != "Other", name
        assert a["data"] and a["shows"] and a["use"] and a["cost"], name # Data, Shows, Use, Cost
        assert all(u and u[0].isupper() for u in a["use"]), name

def test_about_of_a_plot_that_says_nothing():
    from pyspecan.plots.base import Plot
    from pyspecan.plots.format import about_text, cost_text
    class Bare(Plot):
        """Something an extension added"""
        CATEGORY = "Not a category"
    a = Bare.about()
    assert a == {"category": "Other", "data": "", "shows": "Something an extension added", "use": [], "cost": ""}
    assert about_text("Bare", a) == "Bare (Other)\nShows: Something an extension added" # no empty lines
    assert (cost_text(None), cost_text(0.5), cost_text(3), cost_text(16)) == ("", "light, about 0.5x a PSD",
                                                                                "medium, about 3x a PSD", "heavy, about 16x a PSD")

# --- update every N blocks --- #
def test_update_every_skips_blocks_but_not_redraws():
    from pyspecan.plots import layout
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("PSD")(src, every=3)
    drawn = []
    for i in range(7):
        feed(src, model, _two_tones(1024, nfft=256, seed=i))
        drawn.append(p.update() is not None)
    assert drawn == [True, False, False, True, False, False, True] # the 1st, 4th and 7th block
    feed(src, model, _two_tones(1024, nfft=256))
    assert p.update() is None # skipped...
    p.markers.add("peak")
    assert p.update() is not None # ...but the same block again (a redraw after an edit) renders
    assert all(any(s.key == "every" for s in PLOTS.get(n).SETTINGS) for n in PLOTS.names()) # every plot has it
    layout.validate(layout.parse_inline(["Persistence every=4"]))

def test_update_every_keeps_a_plots_own_state():
    """Persistence keeps its histogram in _seen: the every counter must not share that name"""
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("Persistence")(src, every=2)
    drawn = []
    for i in range(4):
        feed(src, model, _two_tones(1024, nfft=256, seed=i))
        drawn.append(p.update() is not None)
    assert drawn == [True, False, True, False]

# --- export --- #
def test_export_traces_table_and_json():
    import csv
    import io

    from pyspecan.plots.export import frame_json, table_csv, traces_csv
    model = FakeModel(nfft=256)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", points=0, t2_mode="blank", t3_mode="blank")
    p.markers.add("peak")
    feed(src, model, _two_tones(1024, nfft=256))
    f = p.update()
    rows = list(csv.reader(io.StringIO(traces_csv(f))))
    assert rows[0] == ["axis", "label", "trace", "x", "y"] and len(rows) == 1 + 256 # one row a point, no z column in 2d
    xs = [float(r[3]) for r in rows[1:]]
    np.testing.assert_allclose(xs, p.bin_freqs(256)) # x as views draw it: the bins' frequencies
    assert {r[2] for r in rows[1:]} == {"t1"}
    t = list(csv.reader(io.StringIO(table_csv(f))))
    assert t[0] == f.table.columns and t[1][1] == "peak"
    assert json.loads(frame_json(f))["axes"][0]["traces"][0]["name"] == "t1"
    iq = PLOTS.get("IQ 3D")(src).update()
    rows = list(csv.reader(io.StringIO(traces_csv(iq))))
    assert rows[0][-1] == "z" and all(r[5] for r in rows[1:]) # 3d: z on every row
    assert table_csv(iq) == ""

# --- gated spectrum, marker trend, autocorrelation --- #
def bursty(n=8000, period=1000, on=300, f=0.2, seed=0):
    """A tone on for `on` of every `period` samples, over weak noise"""
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    x = ((t % period) < on) * np.exp(2j * np.pi * f * t)
    return (x + 1e-3 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)

def test_gated_psd_takes_only_the_frames_inside_the_burst():
    model = FakeModel(nfft=64)
    src = Source(model)
    free = PLOTS.get("PSD")(src, t1_mode="average", avg_count=1000)
    gated = PLOTS.get("PSD")(src, t1_mode="average", avg_count=1000, trig_mode="gated")
    feed(src, model, bursty())
    free.update()
    frame = gated.update()
    readout = dict(frame.readout)
    assert readout["Gate"] == "32 frames in 8 openings" # 4 whole frames of 64 in each 300 sample burst
    assert 4.0 < np.max(gated.last) - np.max(free.last) < 7.0 # not diluted by the 70% off (5.2 dB)
    assert np.median(gated.last) < np.median(free.last) - 20 # no frame cut by a burst's edge splatters over the span
    gate = frame.axes[-1]
    assert gate.xfmt == "time" and len(gate.bands) == 8
    level = next(mk for mk in gate.markers if mk.kind == "hline")
    assert level.edit == "gate_level" # dragged to set the level
    gated.set("gate_length", "0.05") # 50 samples at 1 kS/s: shorter than an FFT
    gated.set("gate_level", "-20")
    frame = gated.update()
    assert dict(frame.readout)["Gate"] == "waiting: open shorter than an FFT"
    assert gated.last is not None # the trace keeps what it had, like an analyzer waiting for its trigger

def test_gated_psd_says_why_before_anything_passes():
    model = FakeModel(nfft=64)
    src = Source(model)
    gated = PLOTS.get("PSD")(src, trig_mode="gated", gate_level="10")
    feed(src, model, bursty())
    frame = gated.update()
    assert dict(frame.readout)["Gate"] == "waiting: never over the level"
    assert frame.axes[-1].traces # the power to set the level by

def test_marker_values_give_numbers_with_units():
    model = FakeModel(nfft=64)
    src = Source(model)
    psd = PLOTS.get("PSD")(src, unit="dBFS")
    psd.markers.add("peak", track=True)
    psd.markers.add("obw")
    psd.markers.add("limit", level=10)
    feed(src, model, tone(640))
    psd.update()
    v = psd.marker_values
    assert v["M1 level"][1] == "dBFS" and v["M1 level"][0] == pytest.approx(0.0, abs=1.5)
    assert v["M1 freq"] == (pytest.approx(100.0, abs=10.0), "Hz")
    assert v["M2 obw"][1] == "Hz" and v["M3 margin"][1] == "dB"

def test_marker_trend_keeps_each_markers_numbers_over_time():
    model = FakeModel(nfft=64)
    src = Source(model)
    tr = PLOTS.get("Marker Trend")(src, unit="dBFS")
    frame = None
    for i in range(3):
        feed(src, model, tone(640, seed=i))
        frame = tr.update()
    assert dict(frame.readout)["Trend"] == "add a marker to trend what it measures"
    tr.markers.add("peak", track=True)
    tr.markers.add("channel", freq="100", bw="50")
    for i in range(4):
        feed(src, model, tone(640, seed=i) * (1 + i))
        frame = tr.update()
    assert [a.ylabel for a in frame.axes] == ["", "dBFS", "Hz"] # the spectrum, then one axis per unit
    level = next(t for t in frame.axes[1].traces if t.name == "M1 level")
    assert len(level.y) == 4 and np.all(np.diff(level.y) > 0) # louder every block
    assert level.x[-1] == 0.0 and level.x[0] == pytest.approx(-3 * 0.64) # seconds ago (640 samples at 1 kS/s)
    tr.markers.remove("M2")
    tr.set("spectrum", False)
    feed(src, model, tone(640))
    frame = tr.update()
    assert "M2 power" not in tr.trend
    assert frame.axes[0].ylabel == "dBFS" and frame.table is not None # the table stays without the spectrum

def test_autocorrelation_finds_a_repetition():
    model = FakeModel(nfft=64)
    src = Source(model)
    ac = PLOTS.get("Autocorrelation")(src, span="0.2") # 200 lags at 1 kS/s
    rng = np.random.default_rng(0)
    word = rng.standard_normal(50) + 1j * rng.standard_normal(50)
    feed(src, model, np.tile(word, 40).astype(np.complex64))
    frame = ac.update()
    readout = dict(frame.readout)
    assert readout["R1"].startswith("50 ms (20 Hz)")
    assert frame.axes[0].markers[0].x == pytest.approx(0.05)
    ac.set("scale", "dB")
    assert ac.update().axes[0].ymax == 0.0

def test_a_failing_plot_is_reported_and_the_others_still_draw(capsys):
    model = FakeModel(nfft=256)
    plots = PlotSet(Source(model))
    bad, good = plots.add("PSD"), plots.add("FFT")
    def boom():
        raise RuntimeError("broken")
    plots.get(bad).update = boom
    frame = Frame([])
    plots.get(good).update = lambda: frame
    seen = []
    assert plots.update(lambda what, e: seen.append((what, str(e)))) == {good: frame}
    assert seen == [(f"plot {bad} (PSD)", "broken")]
    plots.update() # nobody listening: not silent, the traceback goes to stderr
    assert "RuntimeError: broken" in capsys.readouterr().err

def test_shared_text_the_views_use():
    from pyspecan.plots.format import export_filename, fmt_log10
    assert fmt_log10(-3.0) == "1e-3" and fmt_log10(2.0) == "1e2"
    assert export_filename("Frequency vs Time", "csv", "csv") == "pyspecan-frequency-vs-time.csv"
    assert export_filename("PSD", "table", "csv") == "pyspecan-psd-table.csv"

def test_cal_readout_says_where_levels_come_from_and_warns_over_the_input_limit():
    model, src, plots, (a,) = _linked("PSD", cal_db=-10)
    p = plots.get(a)
    assert p.cal_readout() == [] # dB/Hz is not calibrated
    plots.set(a, "unit", "dBuV")
    model.sink = _Calibrated({"offset": -30.0, "accuracy": 0.5, "max_input_dbm": -40.0})
    _tone_level(plots, src, a)
    p.last = p.psd_rows(smooth=False, last=True)[0] # what render keeps
    got = dict(p.cal_readout())
    assert got["Cal"] == "radio, ±0.5 dB" and "Overload" in got # -30 dBm in, limit -40
    plots.set_global("cal_source", "manual")
    assert dict(p.cal_readout()) == {"Cal": "manual"}

def test_multi_segment_limit_has_a_line_a_margin_and_a_step():
    mask = "50:10, 150:10, 150:-35, 250:-35" # the 100 / 120 Hz tones sit under +10, the 200 Hz tone (-30) over -35
    bad = _tones_psd(limit={"points": mask})
    verdict = _rows(bad, "M1")[0][1]
    assert verdict.startswith("FAIL by") and abs(float(verdict.split()[2]) - 5.0) < 0.3
    line = next(t for t in bad.axes[0].traces if t.name == "M1 limit")
    assert list(line.x) == [50, 150, 150, 250] and list(line.y) == [10, 10, -35, -35] # drawn as a polyline by every view
    assert not any(m.kind == "hline" for m in bad.axes[0].markers) # no flat line to drag
    ok = _tones_psd(limit={"points": "50:10, 150:10, 150:-25, 250:-25"})
    assert _rows(ok, "M1")[0][1].startswith("PASS, 5") # the tone at -30 against -25
    low = _tones_psd(limit={"points": "50:-60, 250:-60", "side": "lower"})
    assert _rows(low, "M1")[0][1].startswith("FAIL by") # a lower limit: the noise floor between the tones is under -60
    outside = _tones_psd(limit={"points": "400:0, 450:0", "freq": "-300", "span": "100"}) # nothing of the line in the tested part
    assert _rows(outside, "M1")[0][1] == "outside span"

def test_limit_points_must_be_valid_and_old_limits_still_load():
    from pyspecan.plots.markers import MARKER_KINDS
    from pyspecan.plots.markers.set import MarkerSet
    ms = MarkerSet()
    for bad in ("1M", "1M:x", "2M:-10, 1M:-10", "1M:-10"):
        with pytest.raises(ValueError):
            ms.add("limit", points=bad)
    mid = ms.add("limit", points="1M:-40, 2M:-50")
    assert ms.items[mid]["params"]["points"] == "1M:-40, 2M:-50"
    assert {s.key for s in MARKER_KINDS.get("limit").PARAMS} >= {"points", "preset", "offset"} # a layout from before has none: the defaults are blank
    mid = ms.add("limit", level=-20.0)
    assert ms.items[mid]["params"]["points"] == ""

def test_limit_log_keeps_each_change_of_verdict_and_exports():
    from pyspecan.plots.export import limits_csv
    fs, n = 1000.0, 4096
    t = np.arange(n) / fs
    model = FakeModel(fs=fs, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, window="flattop")
    mid = p.markers.add("limit", level=-20.0)
    for amp in (0.01, 0.01, 1.0, 1.0, 0.01): # -40 dBFS, then a full scale tone, then quiet again
        feed(src, model, (amp * np.exp(2j*np.pi*100*t)).astype(np.complex64))
        p.update()
    assert [e[2] for e in p.markers.log] == ["PASS", "FAIL", "PASS"] and all(e[1] == mid for e in p.markers.log)
    assert p.markers.log[1][3] < 0 and abs(p.markers.log[1][4] - 100) < 2 # the margin, and where it failed
    rows = limits_csv(p.markers.log).splitlines()
    assert rows[0] == "time,marker,verdict,margin_db,freq_hz" and len(rows) == 4 and rows[2].split(",")[2] == "FAIL"
    assert limits_csv([]) == ""
    p.markers.remove(mid)
    assert mid not in p.markers._verdicts

def test_a_plot_with_its_own_rbw_gets_its_own_fft_size():
    from pyspecan.measure import units
    model, src, plots, (a, b) = _linked("PSD", "PSD")
    fs = model.fs = 1e6
    plots.set(a, "unit", "dBFS")
    plots.set(b, "unit", "dBFS")
    plots.set(b, "rbw", "500")
    pa, pb = plots.get(a), plots.get(b)
    assert (pa.rbw, pb.rbw) == ("auto", "500") and pa.plot_nfft() == 1024 # the model's
    n = pb.plot_nfft()
    assert n != 1024 and n & (n - 1) == 0
    model.samples = np.exp(2j * np.pi * 100e3 * np.arange(8 * n) / fs).astype(np.complex64)
    src.tick()
    assert pa.psd_rows(smooth=False).shape[-1] == 1024 and pb.psd_rows(smooth=False).shape[-1] == n
    got = pb.bin_rbw()
    assert 0.7 < got / 500.0 < 1.42
    said = dict(pb.rbw_readout())["RBW"]
    assert said.startswith(fmt_rbw(got)) and ("(asked 500 Hz)" in said) == (abs(got - 500.0) > 10.0) # the FFT size is a power of two: it says what it could not give
    assert dict(pa.rbw_readout())["RBW"] == fmt_rbw(pa.bin_rbw()) # auto asked for nothing
    assert abs(float(pb.psd_rows(smooth=False, last=True).max())) < 1.0 # a full scale tone reads about 0 dBFS (less its scalloping loss) whatever the RBW
    src.tick()
    assert src.needed_nfft >= n # what plots asked for last tick: the model reads blocks to fit it
    frames = plots.update()
    assert all(f is not None for f in frames.values())
    assert units.nfft_for_rbw(fs, 500.0, pb.window) == n
    with pytest.raises(ValueError):
        plots.set(b, "rbw", "-3")
    plots.set(b, "rbw", "AUTO")
    assert pb.plot_nfft() == 1024

def fmt_rbw(v):
    from pyspecan.plots.parse import fmt_hz
    return fmt_hz(v)

def test_model_block_holds_a_frame_of_the_biggest_fft_asked_for():
    from pyspecan.model.base import Model
    class S:
        def __init__(self, model, **kw):
            pass
        def reset(self): pass
        def get_fs(self): return 1e6
    m = Model(S, nfft=1024, sweep_time=1.0)
    small = m.get_block_size()
    m.floor_nfft = 65536
    assert m.get_block_size() >= 65536 > small
    m.floor_nfft = 0
    assert m.get_block_size() == small

def test_vbw_in_hz_is_the_same_bandwidth_for_every_rbw():
    model, src, plots, (a, b) = _linked("PSD", "PSD")
    model.fs = 1e6
    plots.set(b, "rbw", "500")
    plots.link(a, b)
    pa, pb = plots.get(a), plots.get(b)
    plots.set(a, "vbw", "5")
    assert pa.vbw == 5.0 and pa.vbw_bins() == 5.0 # a bare number is bins, as it was
    plots.set(a, "vbw", "10k")
    assert pa.vbw == "10k"
    bins_a, bins_b = pa.vbw_bins(), pb.vbw_bins() # linked: 10 kHz in bins of each plot's own FFT
    assert bins_a == pytest.approx(10e3 / (1e6 / 1024)) and bins_b == pytest.approx(10e3 / (1e6 / pb.plot_nfft()))
    assert bins_b > bins_a
    plots.set(a, "vbw", "0")
    assert pa.vbw_bins() == 0 and plots.get(b).vbw_bins() == 0
    for bad in ("-1", "fast", "-3k"):
        with pytest.raises(ValueError):
            plots.set(a, "vbw", bad)

def test_linked_plots_with_different_rbws_find_their_own_auto_ref_level():
    model, src, plots, (a, b) = _linked("PSD", "PSD")
    for pid in (a, b):
        plots.set(pid, "unit", "dBFS")
    plots.set(b, "rbw", "200")
    plots.link(a, b)
    n = 8192
    model.samples = (np.exp(2j * np.pi * 100 * np.arange(n) / 1000) + 1e-3 * np.random.default_rng(0).standard_normal(n)).astype(np.complex64)
    src.tick()
    frames = plots.update()
    pa, pb = plots.get(a), plots.get(b)
    assert pa.level_key() != pb.level_key()
    assert frames[a].axes[0].ymax != frames[b].axes[0].ymax or pa.level_key() != pb.level_key()
    plots.set(b, "rbw", "auto") # the same RBW again: they share one
    assert pa.level_key() == pb.level_key()
    model.samples = model.samples[:]
    src.tick()
    frames = plots.update()
    assert frames[a].axes[0].ymax == frames[b].axes[0].ymax

def test_psd_quasi_peak_and_cispr_average_traces_weigh_over_blocks():
    model, src, plots, (a,) = _linked("PSD")
    model.fs = 1e6
    plots.set(a, "unit", "dBFS")
    plots.set(a, "vbw", 0)
    plots.set(a, "t1_mode", "quasi-peak")
    plots.set(a, "t2_mode", "cispr average")
    p = plots.get(a)
    assert p.cispr().name == "A" and p.row_dt() == pytest.approx(1024 / 1e6) # cf 0 is under the bands: A
    n = 1024
    for k in range(40):
        x = np.zeros(n * 4, dtype=np.complex64)
        if k % 8 == 0:
            x[:] = np.exp(2j * np.pi * 100e3 * np.arange(n * 4) / 1e6) # a burst in every eighth block
        model.samples = x
        src.tick()
        frame = plots.update()[a]
    names = {t.name: t for t in frame.axes[0].traces}
    qp, av = names["t1"], names["t2"]
    assert qp.y.max() > av.y.max() # quasi-peak over the cispr average of a bursty tone
    assert "CISPR" in dict(frame.readout) and dict(frame.readout)["CISPR"].startswith("band ")
    assert "RBW is" in dict(frame.readout)["CISPR"] # about 1.7 kHz, not the band's
    plots.set(a, "cispr_band", "B")
    assert p.cispr().name == "B" and p._traces[0].data is None # a new band starts the weighted traces over

def _burst(fs=1e6, n=60_000, start=20_000, length=10_000, amp=0.1, f=50e3):
    t = np.arange(n) / fs
    x = 1e-4 * np.random.default_rng(0).standard_normal(n) + 0j
    x[start:start + length] += amp * np.exp(2j * np.pi * f * t[start:start + length])
    return x.astype(np.complex64)

def _zero_span(**kw):
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Zero Span")(src, **kw)
    model.samples = _burst()
    src.tick()
    return model, src, p

def test_zero_span_shows_a_burst_envelope_in_the_plots_unit():
    model, src, p = _zero_span(freq="50k", rbw="20k", unit="dBFS")
    ax = p.update().axes[0]
    y = ax.traces[0].y
    assert ax.xfmt == "time" and abs(ax.xmax - ax.xmin - 60_000 / 1e6) < 3e-3 # the block less the filter's ends
    assert y.max() == pytest.approx(-20.0, abs=0.3) and y.min() < -60 # the burst at -20 dBFS, quiet around it
    on = ax.traces[0].x[y > -23]
    assert 8e-3 < on[-1] - on[0] < 11e-3 # about the 10 ms the burst lasts
    f = p.update()
    assert dict(f.readout)["Trigger"] == "free run" and dict(f.readout)["Frequency"] == "50 kHz"
    p2 = PLOTS.get("Zero Span")(src, freq="50k", rbw="20k", unit="dBm", cal_db=-10.0)
    assert p2.update().axes[0].traces[0].y.max() == pytest.approx(-30.0, abs=0.3)

def test_zero_span_video_and_rf_power_triggers_start_the_screen_before_the_edge():
    for mode in ("video", "rf power"):
        model, src, p = _zero_span(freq="50k", rbw="20k", unit="dBFS", sweep="20m", trig_mode=mode, trig_level=-40.0, trig_pos=25.0)
        f = p.update()
        ax = f.axes[0]
        t, y = ax.traces[0].x, ax.traces[0].y
        assert ax.xmin == pytest.approx(-5e-3) and ax.xmax == pytest.approx(15e-3) # 25% of 20 ms before the trigger
        assert t[np.argmax(y > -40)] == pytest.approx(0.0, abs=1.2e-3) # the edge is at 0
        assert any(m.kind == "hline" and m.edit == "trig_level" and m.y == -40.0 for m in ax.markers)
        assert mode in dict(f.readout)["Trigger"]
    model, src, p = _zero_span(freq="50k", rbw="20k", unit="dBFS", sweep="20m", trig_mode="video", trig_level=0.0)
    f = p.update() # nothing reaches 0 dBFS: waiting, with nothing to hold yet
    assert dict(f.readout)["Trigger"].startswith("waiting for video")

def test_zero_span_errors_say_what_to_change():
    model, src, p = _zero_span(freq="900k", rbw="20k")
    with pytest.raises(ValueError, match="outside"):
        p.update()
    model, src, p = _zero_span(freq="50k", rbw="20")
    with pytest.raises(ValueError, match="settles over more than the block"):
        p.update()
    with pytest.raises(ValueError):
        PLOTS.get("Zero Span")(src, rbw="-5")

def test_zero_span_holds_the_last_screen_while_the_trigger_waits():
    model, src, p = _zero_span(freq="50k", rbw="20k", unit="dBFS", sweep="20m", trig_mode="video", trig_level=-40.0)
    first = p.update()
    assert "waiting" not in dict(first.readout)["Trigger"]
    model.samples = (1e-4 * np.random.default_rng(1).standard_normal(60_000) + 0j).astype(np.complex64) # no burst
    src.tick()
    held = p.update()
    assert dict(held.readout)["Trigger"] == "waiting"
    assert np.array_equal(held.axes[0].traces[0].y, first.axes[0].traces[0].y) # the screen of the last trigger
    assert dict(first.readout)["Trigger"].startswith("video at") # the earlier frame is not changed

def _carrier_psd(spur_db, **markers):
    fs, n = 1e6, 65536
    t = np.arange(n) / fs
    x = (np.exp(2j * np.pi * 100e3 * t) + 10 ** (spur_db / 20) * np.exp(2j * np.pi * 400e3 * t)
         + 1e-5 * np.random.default_rng(0).standard_normal(n)).astype(np.complex64)
    model = FakeModel(fs=fs, nfft=4096)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, window="flattop")
    for kind, params in markers.items():
        p.markers.add(kind, **params)
    feed(src, model, x)
    return p, p.update()

def test_emission_mask_passes_and_fails_by_segment():
    mask = "50k:200k:-30, 200k:600k:-45" # the spur is 300 kHz from the 100 kHz carrier's edge (50k)
    p, ok = _carrier_psd(-60.0, sem={"freq": "100k", "bw": "100k", "mask": mask})
    rows = _rows(ok, "M1")
    assert rows[0][1].startswith("PASS") and len(rows) == 1 + 4 # the verdict and each segment on both sides
    assert any(r[0] == "+200 kHz-600 kHz" and r[1].startswith("+") for r in rows)
    assert [t.name for t in ok.axes[0].traces if t.name.startswith("M1 mask")] == ["M1 mask0-", "M1 mask0+", "M1 mask1-", "M1 mask1+"]
    assert p.markers.log[-1][2] == "PASS"
    p, bad = _carrier_psd(-40.0, sem={"freq": "100k", "bw": "100k", "mask": mask}) # 5 dB over the -45 dBc segment
    head = _rows(bad, "M1")[0][1]
    assert head.startswith("FAIL by") and abs(float(head.split()[2]) - 5.0) < 0.5
    assert any(r[1].startswith("-") for r in _rows(bad, "M1")[1:]) # the segment that failed has a negative margin
    assert p.markers.log[-1][2] == "FAIL"
    _, absolute = _carrier_psd(-60.0, sem={"freq": "100k", "bw": "100k", "mask": "50k:600k:-50", "ref": "abs"})
    assert _rows(absolute, "M1")[0][1].startswith("PASS") # the spur at -60 dBFS under -50 dBFS
    _, off = _carrier_psd(-60.0, sem={"freq": "900k", "bw": "10k"})
    assert _rows(off, "M1")[0][1] == "carrier outside span"
    with pytest.raises(ValueError):
        _carrier_psd(-60.0, sem={"mask": "1M:0:-30"})

def test_spurious_emissions_list_peaks_outside_the_carrier_against_a_limit():
    _, ok = _carrier_psd(-60.0, spurs={"freq": "100k", "bw": "100k", "limit": -50.0})
    rows = _rows(ok, "M1")
    assert "PASS" in rows[0][1] and rows[1][0].startswith("S1 ") and abs(float(rows[1][0].split()[1]) - 400) < 5
    assert not any("OVER" in r[1] for r in rows) and len(rows) == 2 # only the spur, not the noise's own peaks
    _, bad = _carrier_psd(-40.0, spurs={"freq": "100k", "bw": "100k", "limit": -50.0})
    rows = _rows(bad, "M1")
    assert "FAIL" in rows[0][1] and "OVER" in rows[1][1] # 10 dB over
    assert all(abs(float(r[0].split()[1]) - 100) > 40 for r in rows[1:]) # not the carrier
    assert any(t.name == "M1 limit" for t in bad.axes[0].traces)

def test_channel_presets_set_the_bandwidth_and_spacing_unless_typed():
    from pyspecan.plots.markers.band import PRESETS
    assert PRESETS["LTE 5 MHz"] == (4.5e6, 5e6)
    fs, n = 20e6, 65536
    x = (np.random.default_rng(0).standard_normal(n) + 0j).astype(np.complex64)
    def run(channel, acpr):
        model = FakeModel(fs=fs, nfft=4096)
        src = Source(model)
        p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0)
        p.markers.add("channel", **channel)
        p.markers.add("acpr", **acpr)
        feed(src, model, x)
        return p.update()
    f = run({"freq": "0", "preset": "LTE 5 MHz"}, {"freq": "0", "preset": "LTE 5 MHz"})
    assert _rows(f, "M1")[0][0] == "0 Hz / 4.5 MHz" and _rows(f, "M2")[0][0] == "0 Hz / 4.5 MHz"
    assert [r[0] for r in _rows(f, "M2")[1:]] == ["-5 MHz", "+5 MHz"] # the adjacent channels are a channel spacing away
    g = run({"freq": "0", "preset": "LTE 5 MHz", "bw": "3M"}, {"freq": "0", "preset": "LTE 5 MHz", "bw": "3M", "offsets": "4M"})
    assert _rows(g, "M1")[0][0] == "0 Hz / 3 MHz" and _rows(g, "M2")[0][0] == "0 Hz / 3 MHz" # a bandwidth typed wins
    assert [r[0] for r in _rows(g, "M2")[1:]] == ["-4 MHz", "+4 MHz"] # and so does an offset

def test_marker_lines_serialize_for_the_web_with_their_color():
    import json
    for kind, params in (("limit", {"points": "50:10, 150:10, 150:-35"}), ("sem", {"freq": "100k", "bw": "100k"}),
                         ("spurs", {"freq": "100k", "bw": "100k"})):
        _, frame = _carrier_psd(-40.0, **{kind: params})
        lines = [t for t in frame.axes[0].traces if t.name.startswith("M1 ")]
        assert lines and all(t.z is None and t.color.startswith("#") for t in lines), kind
        sent = json.loads(json.dumps(frame.to_dict()))
        assert any(t["name"].startswith("M1 ") for t in sent["axes"][0]["traces"]), kind

def _pulses(**kw):
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Pulse")(src, **kw)
    n, x = 60_000, np.zeros(60_000, dtype=np.complex64)
    for s in range(5_000, 55_000, 10_000):
        x[s:s + 2_000] = 0.1 * np.exp(2j * np.pi * 0.05 * np.arange(2_000))
    model.samples = x + (1e-4 * np.random.default_rng(0).standard_normal(n)).astype(np.complex64)
    src.tick()
    return model, src, p

def test_pulse_plot_measures_the_train_in_the_plots_unit():
    model, src, p = _pulses(unit="dBFS")
    frame = p.update()
    r = dict(frame.readout)
    assert r["Pulses"] == "5" and float(r["Top"].split()[0]) == pytest.approx(-20.0, abs=0.3)
    assert r["Rate"] == "100 Hz" and r["Width"].startswith("2") and r["Width"].endswith("ms")
    assert len(frame.axes[0].bands) == 5 and len(frame.table.rows) == 5
    p2 = PLOTS.get("Pulse")(src, unit="dBm", cal_db=-10.0)
    assert float(dict(p2.update().readout)["Top"].split()[0]) == pytest.approx(-30.0, abs=0.3)
    frame.to_dict()

def test_pulse_plot_with_no_pulses_says_so():
    model, src, p = _pulses(unit="dBFS")
    model.samples = np.full(60_000, 0.1 + 0j, dtype=np.complex64)
    src.tick()
    r = dict(p.update().readout)
    assert r["Pulses"].startswith("none")


def test_dbuv_per_m_adds_the_antenna_factor_per_bin_and_needs_a_table(tmp_path):
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    model.samples = _burst(amp=0.1)
    src.tick()
    af = tmp_path / "af.csv"
    af.write_text("-500k, 10\n500k, 30\n") # baseband, 10 dB at the left edge and 30 at the right
    base = PLOTS.get("PSD")(src, unit="dBuV", cal_db=-10.0, smooth=False, vbw=0)
    p = PLOTS.get("PSD")(src, unit="dBuV/m", cal_db=-10.0, antenna=str(af), vbw=0)
    a, b = base.psd_rows()[-1], p.psd_rows()[-1]
    freqs = p.bin_freqs(len(a))
    assert (b - a) == pytest.approx(np.interp(freqs, [-5e5, 5e5], [10, 30]), abs=1e-3)
    assert dict(p.update().readout)["Antenna"].startswith("2 points")
    nofile = PLOTS.get("PSD")(src, unit="dBuV/m", vbw=0)
    with pytest.raises(ValueError, match="antenna factor"):
        nofile.update()
    with pytest.raises(ValueError):
        PLOTS.get("PSD")(src, antenna=str(tmp_path / "nope.csv"))

def test_zero_span_in_dbuv_per_m_adds_the_factor_at_its_frequency(tmp_path):
    af = tmp_path / "af.csv"
    af.write_text("-500k, 12\n500k, 12\n")
    _, _, p = _zero_span(freq="50k", rbw="20k", unit="dBuV", cal_db=-10.0)
    _, _, q = _zero_span(freq="50k", rbw="20k", unit="dBuV/m", cal_db=-10.0, antenna=str(af))
    assert q.update().axes[0].traces[0].y.max() == pytest.approx(p.update().axes[0].traces[0].y.max() + 12.0, abs=0.05)


def _noise_model(level, n=262_144, seed=0):
    rng = np.random.default_rng(seed)
    return ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * level / np.sqrt(2)).astype(np.complex64)

def _capture(model, src, p, name, level, blocks=3):
    p.act(name)
    for i in range(blocks):
        model.samples = _noise_model(level, seed=hash((name, i)) % 1000)
        src.tick()
        frame = p.update()
    return frame

def test_noise_figure_captures_hot_and_cold_and_reads_the_y_factor():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Noise Figure")(src, enr=15.0, average=3)
    model.samples = _noise_model(0.01)
    src.tick()
    assert "capture hot and cold" in dict(p.update().readout)["Next"]
    F = 10 ** 0.4 # a 4 dB noise figure
    enr = 10 ** 1.5
    frame = _capture(model, src, p, "cold", 0.01)
    assert dict(frame.readout)["Captured"] == "cold"
    frame = _capture(model, src, p, "hot", 0.01 * np.sqrt(1 + enr / F))
    r = dict(frame.readout)
    assert r["Captured"] == "hot, cold" and "Capturing" not in r
    assert float(r["System NF"].split()[0]) == pytest.approx(4.0, abs=0.3)
    assert [a.ylabel for a in frame.axes] == ["Noise figure (dB)", "Noise (dB/Hz)"] # the live spectrum under it
    frame.to_dict()
    p.act("clear")
    assert "Next" in dict(p.update().readout)

def test_noise_figure_with_a_calibration_reads_the_device_and_its_gain():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Noise Figure")(src, enr=15.0, average=2)
    enr = 10 ** 1.5
    f_rx, f_dut, g = 10 ** 0.8, 10 ** 0.3, 10 ** 1.0
    f_sys = f_dut + (f_rx - 1) / g
    base = 1e-4 # one unit of kTB, as a noise power
    _capture(model, src, p, "cal cold", np.sqrt(base * f_rx), 2)
    _capture(model, src, p, "cal hot", np.sqrt(base * (f_rx + enr)), 2)
    _capture(model, src, p, "cold", np.sqrt(base * g * f_sys), 2)
    frame = _capture(model, src, p, "hot", np.sqrt(base * g * (f_sys + enr)), 2)
    r = dict(frame.readout)
    assert float(r["Device NF"].split()[0]) == pytest.approx(3.0, abs=0.4)
    assert float(r["Gain"].split()[0]) == pytest.approx(10.0, abs=0.4)
    assert [a.ylabel for a in frame.axes] == ["Noise figure (dB)", "Gain (dB)", "Noise (dB/Hz)"]

def test_noise_figure_enr_can_be_a_table_and_a_source_that_does_nothing_says_so(tmp_path):
    t = tmp_path / "enr.csv"
    t.write_text("-500k, 14\n500k, 16\n")
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Noise Figure")(src, enr=str(t), average=2)
    assert p.enr_db(np.array([0.0]))[0] == pytest.approx(15.0)
    with pytest.raises(ValueError):
        PLOTS.get("Noise Figure")(src, enr=str(tmp_path / "nope.csv"))
    for name in ("cold", "hot"): # the very same noise: the source made no difference
        p.act(name)
        for _ in range(2):
            model.samples = _noise_model(0.01)
            src.tick()
            frame = p.update()
    assert dict(frame.readout)["Noise figure"].startswith("none")


def test_zero_span_external_trigger_shows_the_block_after_an_event_and_holds_otherwise():
    model, src, p = _zero_span(freq="50k", rbw="20k", unit="dBFS", trig_mode="external")
    assert dict(p.update().readout)["Trigger"] == "waiting for the external trigger" # nothing came yet
    src.trigger()
    model.samples = _burst()
    src.tick()
    frame = p.update()
    assert dict(frame.readout)["Trigger"] == "external" and frame.axes[0].traces[0].y.max() == pytest.approx(-20.0, abs=0.3) and p.fired
    assert dict(p.update().readout)["Trigger"] == "external" # a redraw of the same block still shows it
    model.samples = _burst(amp=0.0)
    src.tick() # no event on this one: the triggered screen is held
    held = p.update()
    assert dict(held.readout)["Trigger"] == "waiting" and held.axes[0].traces[0].y.max() == pytest.approx(-20.0, abs=0.3)


def _hits(n=1024, frames=8, hit_frames=(2, 5), amp=0.05, f=100e3):
    """frames of noise with a tone in some of them"""
    rng = np.random.default_rng(3)
    x = 1e-4 * (rng.standard_normal(n * frames) + 0j)
    t = np.arange(n) / 1e6
    for k in hit_frames:
        x[k * n:(k + 1) * n] += amp * np.exp(2j * np.pi * f * t)
    return x.astype(np.complex64)

def test_mask_trigger_keeps_only_the_frames_that_break_the_mask():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", trig_mode="mask", mask="-400k:-60, 400k:-60", vbw=0, window="rect")
    model.samples = _hits()
    src.tick()
    frame = p.update()
    r = dict(frame.readout)
    assert r["Mask"].startswith("2 of 8 frames break it") and "99.61 kHz" in r["Mask"] and p.fired # the bin the tone falls in
    names = [t.name for t in frame.axes[0].traces]
    assert "mask" in names
    assert max(t.y.max() for t in frame.axes[0].traces if t.name != "mask") > -30 # the tone's frame is in the trace
    model.samples = _hits(hit_frames=())
    src.tick()
    held = p.update()
    assert dict(held.readout)["Mask"].startswith("waiting: none of 8") and not p.fired
    assert max(t.y.max() for t in held.axes[0].traces if t.name != "mask") > -30 # the triggered trace is held
    below = PLOTS.get("PSD")(src, unit="dBFS", trig_mode="mask", mask="-400k:-160, 400k:-160", mask_side="below", vbw=0, window="rect")
    model.samples = _hits()
    src.tick()
    assert dict(below.update().readout)["Mask"].startswith("waiting: none of 8") # nothing is under -160 dBFS
    nomask = PLOTS.get("PSD")(src, unit="dBFS", trig_mode="mask")
    assert dict(nomask.update().readout)["Mask"].startswith("set the mask")
    frame.to_dict()


def test_persistence_reads_the_probability_of_intercept():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Persistence")(src, poi_time="2m")
    model.samples = _hits()
    src.tick()
    r = dict(p.update().readout)
    hop = src.hop("rt", 1024)
    assert r["100% POI"] == fmt_time((1024 + hop - 1) / 1e6)
    assert r["POI at 2 ms"] == "100%" # longer than a frame and a hop
    q = PLOTS.get("Persistence")(src, poi_time=f"{(1024 + hop // 2) / 1e6}")
    assert next(v for k, v in q.update().readout if k.startswith("POI at")) == "50%"
    short = PLOTS.get("Persistence")(src, poi_time="500u")
    assert "reads low" in next(v for k, v in short.update().readout if k.startswith("POI at"))


def _noise_tone(amp=0.1, f=100e3, floor=1e-3, n=262_144, seed=2):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / 1e6
    x = amp * np.exp(2j * np.pi * f * t) + floor * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)
    return x.astype(np.complex64)

def _cells(plot):
    return {r.cells[0]: r.cells for r in plot.update().table.rows}

def test_wcdma_preset_reads_acpr_through_a_root_raised_cosine_filter():
    model = FakeModel(fs=20e6, nfft=4096)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, smooth=False)
    mid = p.markers.add("acpr", freq="0", preset="WCDMA")
    q = PLOTS.get("PSD")(src, unit="dBFS", vbw=0)
    q.markers.add("acpr", freq="0", preset="WCDMA", filter="rect")
    assert p.markers.items[mid]["params"]["preset"] == "WCDMA" and BandPresets.alpha({"preset": "WCDMA", "filter": ""}) == 0.22
    assert BandPresets.alpha({"preset": "LTE 5 MHz", "filter": ""}) is None
    assert BandPresets.alpha({"preset": "WCDMA", "filter": "rect"}) is None and BandPresets.alpha({"filter": "rrc", "rolloff": 0.35}) == 0.35
    n = 1 << 21
    rng = np.random.default_rng(1)
    model.samples = (0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    src.tick()
    for plot in (p, q):
        rows = [r.cells for r in plot.update().table.rows]
        assert abs(float(rows[1][-1].split()[0])) < 1.5 and "dBc" in rows[1][-1] # flat noise: about 0 dBc either way

def test_noise_marker_and_counter_marker():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBm/Hz", cal_db=0.0, vbw=0)
    p.markers.add("noise", freq="300k", bw="100k")
    p.markers.add("counter")
    model.samples = _noise_tone(f=123_456.0)
    src.tick()
    rows = _cells(p)
    assert rows["M1"][-1].endswith("dBm/Hz")
    assert float(rows["M1"][-1].split()[0]) == pytest.approx(10 * np.log10(1e-6 / 1e6), abs=1.0) # variance 1e-6 over 1 MHz
    assert float(rows["M2"][2].split()[0].replace(",", "")) == pytest.approx(123_456.0, abs=40) # a bin is 977 Hz wide

def test_noise_correction_takes_the_stored_noise_out_of_power_measurements():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBFS", vbw=0, window="rect")
    p.markers.add("channel", freq="0", bw="800k")
    model.samples = _noise_tone(amp=0.0, floor=0.03)
    src.tick()
    raw = float(_cells(p)["M1"][-1].split()[0]) # the analyzer's noise alone reads its own power
    p.act("store noise")
    p.set("noise_corr", True)
    assert dict(p.update().readout)["Noise correction"] == "on"
    model.samples = _noise_tone(amp=0.1, floor=0.03, seed=5) # now a tone 10 dB (power) over the noise in the band
    src.tick()
    with_tone = float(_cells(p)["M1"][-1].split()[0])
    p.set("noise_corr", False)
    uncorrected = float(_cells(p)["M1"][-1].split()[0])
    tone_dbfs = 10 * np.log10(0.1 ** 2)
    assert abs(with_tone - tone_dbfs) < 0.6 and uncorrected > with_tone + 0.0 # the correction takes the noise's power out
    assert raw > with_tone - 20 # sanity: the noise alone is far under the tone
    r = dict(p.update().readout)
    assert "Noise correction" not in r
    p.set("noise_corr", True)
    assert float(dict(p.update().readout)["Over the noise"].split()[0]) > 3
    p.act("clear noise")
    assert p.noise is None and "no noise stored" in dict(p.update().readout)["Noise correction"]
    with pytest.raises(ValueError):
        PLOTS.get("PSD")(src).act("store noise")


def test_emc_limit_presets_draw_the_standards_line_in_its_unit():
    from pyspecan.measure import limits
    for name, lim in limits.LIMITS.items():
        pts = lim["points"]
        assert lim["unit"] in ("dBuV", "dBuV/m") and len(pts) >= 4, name
        assert all(b[0] >= a[0] for a, b in zip(pts, pts[1:])), name # frequencies never go back
    b_qp = dict(limits.LIMITS["CISPR 32 B conducted QP"]["points"])
    slope = [v for f, v in limits.LIMITS["CISPR 32 B conducted QP"]["points"] if f <= 500e3]
    assert b_qp[150e3] == 66.0 and b_qp[30e6] == 60.0 and slope[0] == 66.0 and slope[-1] == 56.0 and slope == sorted(slope, reverse=True)
    pts, unit, det = limits.get("CISPR 32 B radiated 10 m", -6.0)
    assert unit == "dBuV/m" and det == "quasi-peak" and pts[0] == (30e6, 24.0) and pts[-1] == (1e9, 31.0)
    with pytest.raises(ValueError):
        limits.get("nope")
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("PSD")(src, unit="dBuV", cal_db=-10.0, vbw=0)
    mid = p.markers.add("limit", preset="CISPR 32 B conducted QP")
    model.samples = _noise_tone(amp=0.1, f=250e3)
    src.tick()
    frame = p.update()
    cells = [r.cells for r in frame.table.rows]
    assert any("CISPR 32 B conducted QP, quasi-peak" in c for c in cells) and any(c[-1].startswith(("PASS", "FAIL")) for c in cells)
    assert any(t.name == f"{mid} limit" for t in frame.axes[0].traces) # the line is drawn
    wrong = PLOTS.get("PSD")(src, unit="dBm", vbw=0)
    wrong.markers.add("limit", preset="CISPR 32 B conducted QP")
    assert "needs the unit dBuV" in wrong.update().table.rows[0].cells[-1]


def test_frequency_stability_reads_drift_and_the_allan_deviation():
    model = FakeModel(fs=100e3, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Frequency Stability")(src)
    t = np.arange(200_000) / 100e3
    model.samples = np.exp(2j * np.pi * (10e3 * t + 0.5 * 50.0 * t ** 2)).astype(np.complex64)
    src.tick()
    frame = p.update()
    r = dict(frame.readout)
    assert float(r["Drift"].split()[0]) == pytest.approx(50.0, rel=0.1) and r["Carrier"].startswith("10")
    assert [a.ylabel for a in frame.axes][1] == "Allan deviation" and frame.axes[1].xlog and frame.axes[1].yfmt == "log10"
    assert "Best" in r
    frame.to_dict()
    short = PLOTS.get("Frequency Stability")(src, bw="0")
    with pytest.raises(ValueError):
        short.update()

def test_auto_ref_level_leaves_headroom_and_follows_a_max_hold():
    model, src, plots, (a,) = _linked("PSD")
    psd = plots.get(a)
    psd.set("scale_div", 10.0)
    assert psd.resolve_ref(np.array([-90.0, -20.0])) == -10.0 # a division over the peak, on a whole division
    assert psd.resolve_ref(np.array([-90.0, -15.0])) == -10.0 # holds still under the top
    assert psd.resolve_ref(np.array([-90.0, -5.0])) == 0.0    # a max hold climbing over the top raises it (the floor kept on)
    assert psd.resolve_ref(np.array([-90.0, -40.0])) == 0.0   # the peak falling back does not lower it

def test_vbw_keeps_the_ends_level():
    rng = np.random.default_rng(0)
    floor = -90 + rng.standard_normal((4, 1024)) # a flat noise floor: smoothing must not bend its ends
    for smooth in (3.0, 10.0, 40.0):
        got = vbw_rows(floor, smooth)
        assert abs(got[:, :8].mean() - got[:, 500:524].mean()) < 0.5
        assert abs(got[:, -8:].mean() - got[:, 500:524].mean()) < 0.5
    slope = np.linspace(-100, -60, 512) # and a slope keeps its slope up to the edge
    np.testing.assert_allclose(vbw_rows(slope, 10.0)[[0, -1]], slope[[0, -1]], atol=1.0)

def test_spectrogram_color_range_clips_and_recolors_the_history():
    model, src, plots, (a,) = _linked("Spectrogram")
    for _ in range(3):
        feed(src, model, tone(4096))
        frame = plots.update()[a]
    ax = frame.axes[0]
    assert ax.zmax - ax.zmin == 100.0 and ax.image.data.shape[0] == 1 # auto: the ref level and 10 divisions, a new row a tick
    plots.set(a, "color_min", "-60")
    plots.set(a, "color_max", "-20")
    feed(src, model, tone(4096))
    frame = plots.update()[a]
    ax = frame.axes[0]
    assert (ax.zmin, ax.zmax) == (-60.0, -20.0)
    assert ax.image.clear and ax.image.data.shape[0] == 4 # the whole history again, in the new colors: nothing lost
    feed(src, model, tone(4096))
    assert plots.update()[a].axes[0].image.data.shape[0] == 1 # then one row a tick again
    plots.set(a, "color_max", "-70") # under the min: a division over it
    assert plots.get(a).level_range(np.array([0.0])) == (-60.0, -50.0)

def test_fit_levels_spans_the_floor_to_the_peak():
    model, src, plots, (a,) = _linked("Spectrogram")
    spg = plots.get(a)
    with pytest.raises(ValueError):
        spg.act("fit levels")
    feed(src, model, tone(4096))
    plots.update()
    spg.act("fit levels")
    rows = spg.history_levels().astype(np.float32)
    assert spg.color_max >= rows.max() and spg.color_min <= np.percentile(rows, 2) <= spg.color_min + 1

def test_store_flat_takes_the_roll_off_out_of_every_spectrum():
    model, src, plots, (a, b) = _linked("PSD", "Spectrogram")
    n = 8192
    rng = np.random.default_rng(0)
    taps = np.array([0.15, 0.7, 0.15])                  # a low pass: the band's edges roll off, 8 dB at fs/2
    def block():
        x = (rng.standard_normal(n + 2) + 1j * rng.standard_normal(n + 2)) * 0.01
        return np.convolve(x, taps, mode="valid").astype(np.complex64)
    def edges(trace):
        return float(np.mean(trace[:32]) - np.median(trace[len(trace) // 4: 3 * len(trace) // 4]))
    plots.set(a, "t1_mode", "average")
    for _ in range(10):
        feed(src, model, block())
        plots.update()
    psd = plots.get(a)
    assert edges(psd.last) < -3
    psd.act("store flat")
    assert src.flatness is not None and src.flatness.edge_db() > 3
    for _ in range(10):
        feed(src, model, block())
        frames = plots.update()
    assert abs(edges(psd.last)) < 1.5
    assert abs(edges(plots.get(b).last)) < 3 # the spectrogram too: one correction for every spectrum
    assert any(k == "Flatness" for k, _ in frames[a].readout)
    plots.set(a, "flat_corr", False)
    feed(src, model, block())
    plots.update()
    assert edges(plots.get(b).last) < -3
    psd.act("clear flat")
    assert src.flatness is None

def test_spectrogram_rows_are_time_and_history_can_be_a_time():
    model, src, plots, (a,) = _linked("Spectrogram")
    block = tone(4096) # 4096 samples a block at FakeModel's rate: the time of a row
    dt = len(block) / src.fs
    feed(src, model, block)
    im = plots.update()[a].axes[0].image
    assert im.rows == 256 and im.span == pytest.approx(256 * dt)
    plots.set(a, "max_count", f"{100 * dt}s")
    for _ in range(3):
        feed(src, model, block)
        frame = plots.update()[a]
    im = frame.axes[0].image
    assert im.rows == 100 and im.span == pytest.approx(100 * dt) # the rows that span the time asked
    assert dict(frame.readout)["History"].startswith("100 rows")
    for bad in ("0", "5000", "soon"):
        with pytest.raises(ValueError):
            plots.set(a, "max_count", bad)

def test_spectrogram_level_scale_counts_its_history():
    model, src, plots, (a,) = _linked("Spectrogram")
    plots.set(a, "max_count", "3")
    for _ in range(5):
        feed(src, model, tone(4096))
        ax = plots.update()[a].axes[0]
    lv, spg = ax.levels, plots.get(a)
    assert sum(lv.counts) == 3 * 1024 # the three rows kept, every bin of them: the older ones left the count
    assert lv.edit == ("color_min", "color_max") and (lv.lo, lv.hi) == (ax.zmin, ax.zmax)
    rows = spg.history_levels().astype(np.float32)
    assert lv.start <= rows.min() and lv.start + lv.step * len(lv.counts) >= rows.max()
    lo, hi = lv.range()
    assert lo < min(lv.lo, lv.start) and hi > lv.hi

def test_auto_top_keeps_the_noise_floor_on_screen():
    from pyspecan.plots.freq import auto_top, noise_floor
    def top_of(y, div):
        return auto_top(float(y.max()), noise_floor(y), div)
    rng = np.random.default_rng(0)
    def trace(peak, floor):
        y = floor + 2 * rng.standard_normal(1024)
        y[500:504] = peak
        return y
    for div in (10.0, 5.0, 2.0):
        for peak, floor in ((-20, -100), (-60, -105), (-62, -100), (-40, -70)):
            y = trace(peak, floor)
            top = auto_top(float(y.max()), noise_floor(y), div)
            assert top - 10 * div <= np.percentile(y, 5) - 0.5 * div + 1e-9 # the floor always shows
            if y.max() + 0.5 * div - np.percentile(y, 5) <= 9.5 * div: # they fit: the peak too
                assert top > y.max()
    assert top_of(trace(-20, -100), 10.0) == -10.0 # room for both: a division over the peak, on a division
    assert top_of(trace(-20, -100), 5.0) < -20        # no room: the floor stays, the peak goes over the top

def test_auto_ref_follows_the_floor_down_and_rises_no_further_than_it_allows():
    model, src, plots, (a,) = _linked("PSD")
    psd = plots.get(a)
    psd.set("scale_div", 5.0)
    rng = np.random.default_rng(2)
    floor = lambda lvl, peak=None: np.concatenate([lvl + rng.standard_normal(1000), [] if peak is None else [peak]])
    top = psd.resolve_ref(floor(-90, -60))
    assert top - 50 < -92
    assert psd.resolve_ref(floor(-90, -60)) == top # holds
    low = psd.resolve_ref(floor(-120, -60))        # the floor fell under the bottom: fit again
    assert low - 50 < -122
    assert psd.resolve_ref(floor(-120, -10)) - 50 < -122 # a peak far over: the floor still shows

def test_auto_ref_fits_again_when_the_scale_changes():
    model, src, plots, (a,) = _linked("PSD")
    rng = np.random.default_rng(1)
    def block():
        x = (rng.standard_normal(8192) + 1j * rng.standard_normal(8192)) * 1e-3
        return (x + 0.0015 * np.exp(2j * np.pi * 0.1 * np.arange(8192))).astype(np.complex64) # ~40 dB over the floor
    feed(src, model, block())
    plots.update()
    plots.set(a, "scale_div", 5.0)
    feed(src, model, block())
    ax = plots.update()[a].axes[0]
    drawn = np.concatenate([np.asarray(t.y) for t in ax.traces])
    assert drawn.max() - np.percentile(drawn, 5) < 45 # they fit 10 divisions of 5 dB
    assert ax.ymax > drawn.max() and ax.ymin < np.percentile(drawn, 5) # peak and floor both on screen at 5 dB/div

def test_persistence_auto_keeps_the_noise_floor_on_screen():
    model, src, plots, (a,) = _linked("Persistence")
    plots.set(a, "scale_div", 5.0)
    rng = np.random.default_rng(3)
    for _ in range(3):
        x = (rng.standard_normal(8192) + 1j * rng.standard_normal(8192)) * 1e-3
        feed(src, model, (x + 0.5 * np.exp(2j * np.pi * 0.1 * np.arange(8192))).astype(np.complex64)) # 80 dB over the floor
        ax = plots.update()[a].axes[0]
    from pyspecan.plots.source import RT
    rows = plots.get(a).smooth(plots.get(a).psd_rows(RT, smooth=False))
    assert rows.max() - np.percentile(rows, 5) > 50          # they can not both fit 10 divisions of 5 dB
    assert ax.ymin < np.percentile(rows, 5)                   # the floor is on screen, the tone over the top

# --- 0.9.0 regressions --- #
def _noise(n=4096, level=0.01, seed=0):
    rng = np.random.default_rng(seed)
    return ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * level).astype(np.complex64)

def test_a_redraw_adds_no_spectrogram_row():
    for name in ("Spectrogram", "3D Spectrogram", "Surface Spectrogram"):
        model = FakeModel(nfft=64)
        src = Source(model)
        plot = PLOTS.get(name)(src)
        for _ in range(5):
            feed(src, model, tone(256))
            plot.update()
        for lo in range(10): # stopped, dragging Color min
            plot.set("color_min", f"{-100 - lo}")
            frame = plot.update()
        assert len(plot.history_levels()) == 5, name
        if name == "Spectrogram":
            assert frame.axes[0].image.clear and len(frame.axes[0].image.data) == 5 # the whole history, not appended again

def test_a_gap_between_renders_does_not_cut_a_spectrogram_history_in_time():
    model = FakeModel(fs=1000.0, nfft=64)
    model.sink = type("S", (), {"block_index": 0, "block_time": None, "front_end": lambda self: (),
                                "level_calibration": lambda self: None})()
    src = Source(model)
    plot = PLOTS.get("Spectrogram")(src, max_count="10s")
    def block(render=True):
        model.sink.block_index += 100 # 0.1 s a block
        feed(src, model, tone(100))
        if render:
            plot.update()
    for _ in range(80):
        block()
    for _ in range(300): # another tab shown for 30 s
        block(render=False)
    for _ in range(5):
        block()
    assert len(plot.history_levels()) == 85 and plot.history_rows() == 100

def test_linked_psd_and_spectrogram_agree_on_the_auto_ref_level_when_their_floors_differ():
    model, src, plots, (a, b) = _linked("PSD", "RT Spectrogram")
    plots.link(a, b)
    plots.set(a, "scale_div", 5.0)
    seen = []
    for i in range(10):
        feed(src, model, (np.exp(2j * np.pi * 100 * np.arange(4096) / 1000) + _noise(level=1e-3, seed=i)).astype(np.complex64))
        frames = plots.update()
        seen.append((frames[a].axes[0].ymax, frames[b].axes[0].zmax))
    assert len(set(seen[2:])) == 1 and seen[-1][0] == seen[-1][1], seen

def test_store_flat_leaves_the_transducer_table_in_the_levels(tmp_path):
    table = tmp_path / "t.csv"
    table.write_text("-500,0\n500,20\n")
    model = FakeModel(nfft=1024)
    src = Source(model)
    from pyspecan.plots.base import default_globals
    psd = PLOTS.get("PSD")(src, unit="dBm", globals={**default_globals(), "transducer": str(table)})
    feed(src, model, _noise(65536))
    psd.update()
    slope = lambda: float(np.mean(psd.last[-64:]) - np.mean(psd.last[:64]))
    before = slope()
    psd.act("store flat")
    feed(src, model, _noise(65536))
    psd.update()
    assert before > 15 and slope() == pytest.approx(before, abs=3)

def test_a_flatness_is_not_applied_to_another_front_end():
    model = FakeModel(nfft=1024)
    front = ["radio a"]
    model.sink = type("S", (), {"block_index": None, "block_time": None, "front_end": lambda self: (front[0],),
                                "level_calibration": lambda self: None})()
    src = Source(model)
    psd = PLOTS.get("PSD")(src)
    feed(src, model, _noise(8192))
    psd.update()
    psd.act("store flat")
    assert src.flat_gain(src.fs, 1024) is not None
    front[0] = "radio b"
    assert src.flat_gain(src.fs, 1024) is None
    feed(src, model, _noise(8192))
    assert "not applied" in _readout(psd.update())["Flatness"]
    front[0] = "radio a"
    assert src.flat_gain(src.fs, 1024) is not None


def _tone_block(f, amp=0.1, noise=0.0, n=1 << 16, fs=1e6, seed=3):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / fs
    x = amp * np.exp(2j * np.pi * f * t) + noise * (rng.normal(size=n) + 1j * rng.normal(size=n))
    return x.astype(np.complex64)

def test_frequency_counter_reads_the_tone_and_says_what_it_does_not_know():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Frequency Counter")(src)
    model.samples = _tone_block(123456.789, noise=0.01)
    src.tick()
    r = dict(p.update().readout)
    assert float(r["Frequency"].replace(",", "").split()[0]) == pytest.approx(123456.789, abs=0.05)
    assert "not stated" in r["Reference"] and "Uncertainty" not in r
    p.set("ppm", "1")
    src.tick()
    frame = p.update()
    r = dict(frame.readout)
    assert "1 ppm" in r["Reference"] and "Uncertainty" in r
    frame.to_dict()
    with pytest.raises(ValueError):
        p.set("ppm", "-1")

def test_lock_in_recovers_a_tone_under_the_noise_and_its_phase():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Lock-in")(src, ref="50k", tc="2m")
    model.samples = _tone_block(50e3, amp=0.01, noise=0.1)
    src.tick()
    frame = p.update()
    r = dict(frame.readout)
    assert float(r["R"].split()[0]) == pytest.approx(-40.0, abs=1.5)
    assert float(r["Noise bandwidth"].split()[0]) == pytest.approx(250.0)
    assert [a.ylabel for a in frame.axes] == ["R (dBFS)", "Phase (deg)"]
    frame.to_dict()

def test_power_meter_reads_power_with_the_calibration_and_says_when_it_has_none():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Power Meter")(src, unit="dBFS")
    model.samples = _tone_block(100e3, amp=0.5)
    src.tick()
    r = dict(p.update().readout)
    assert float(r["Average"].split()[0]) == pytest.approx(-6.02, abs=0.05) and float(r["Crest"].split()[0]) == pytest.approx(0.0, abs=0.01)
    assert "ratio" in r["Level"]
    q = PLOTS.get("Power Meter")(src, unit="dBm", cal_db=-30.0, cal_source="manual")
    r = dict(q.update().readout)
    assert float(r["Average"].split()[0]) == pytest.approx(-6.02 - 30.0, abs=0.05) and "not stated" in r["Accuracy"]
    q.set("accuracy", "0.5")
    assert "0.5 dB sensor" in dict(q.update().readout)["Uncertainty"]
    narrow = PLOTS.get("Power Meter")(src, unit="dBFS", freq="300k", bw="20k")
    assert float(dict(narrow.update().readout)["Average"].split()[0]) < -60.0
    wide = PLOTS.get("Power Meter")(src, unit="dBFS", freq="450k", bw="400k")
    with pytest.raises(ValueError):
        wide.update()


def test_persistence_poi_gives_the_strict_duration_and_the_one_within_a_level_accuracy():
    model = FakeModel(fs=1e6, nfft=1024, overlap=0.75)
    src = Source(model)
    p = PLOTS.get("Persistence")(src, window="blackman")
    model.samples = _tone_block(100e3, amp=0.1, n=1 << 14)
    src.tick()
    r = dict(p.update().readout)
    from pyspecan.plots.settings import parse_time
    strict, loose = parse_time(r["100% POI"].replace(" ", "")), parse_time(r["100% POI, 1 dB"].replace(" ", ""))
    assert 0 < loose < strict          # a burst that only reads 1 dB low is seen sooner than one that reads full level
    p.set("poi_tol", 3.0)
    src.tick()
    assert "100% POI, 3 dB" in dict(p.update().readout)


def test_persistence_says_whether_the_analysis_was_gapless():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Persistence")(src)
    model.samples = _tone_block(100e3, n=1 << 14)
    src.tick()
    assert dict(p.update().readout)["Gaps"] == "none: a recording"
    class Dev:
        caps = type("C", (), {"loss_detection": "partial"})()
    sink = type("S", (), {"RADIO": True, "dropped": 0, "skipped": 0, "dev": Dev()})()
    model.sink = sink
    assert "none seen" in dict(p.update().readout)["Gaps"] and "partial" in dict(p.update().readout)["Gaps"]
    Dev.caps = type("C", (), {"loss_detection": "complete"})()
    assert dict(p.update().readout)["Gaps"] == "none lost or skipped"
    sink.skipped = 3
    sink.dropped = 40
    assert dict(p.update().readout)["Gaps"].startswith("40 lost, 3 skipped")
    assert src.losses()["detection"] == "complete"
    sink.dev = None
    assert src.losses()["detection"] == "unknown"


def _ook(bits_per_symbol_samples, symbols, noise=0.02, seed=4):
    rng = np.random.default_rng(seed)
    env = np.repeat(np.asarray(symbols, dtype=float), bits_per_symbol_samples)
    n = len(env)
    x = env * np.exp(2j * np.pi * 0.1 * np.arange(n)) + noise * (rng.normal(size=n) + 1j * rng.normal(size=n))
    return x.astype(np.complex64)

def test_logic_reads_a_uart_out_of_a_keyed_carrier():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    msg = b"Hi SDR"
    symbols = [1] * 30
    for b in msg:
        symbols += [0] + [(b >> k) & 1 for k in range(8)] + [1]
    symbols += [1] * 30
    model.samples = _ook(100, symbols)           # 100 us a bit: 10 kbaud
    src.tick()
    p = PLOTS.get("Logic")(src, decode="uart", average=10)
    frame = p.update()
    r = dict(frame.readout)
    assert r["Text"] == "Hi SDR" and r["Errors"] == "0" and r["Bytes"] == "6"
    assert float(r["Bit time"].split()[0]) == pytest.approx(100.0, rel=0.03) and r["Bit rate"].startswith("10")
    assert [row.cells[2] for row in frame.table.rows] == list("Hi SDR") and len(frame.axes) == 2
    frame.to_dict()
    wrong = PLOTS.get("Logic")(src, decode="uart", average=10, parity="even")   # the stream has no parity bit: the frames fail
    assert int(dict(wrong.update().readout)["Errors"]) > 0
    bits = PLOTS.get("Logic")(src, decode="bits", average=10).update()
    assert dict(bits.readout)["Bits"] and bits.table.rows[0].cells[1].isdigit()
    steady = PLOTS.get("Logic")(src, average=10)
    model.samples = _ook(100, [1] * 50)
    src.tick()
    assert "no two levels" in dict(steady.update().readout)["Signal"]

def test_logic_reads_manchester_and_inverts():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    bits = [1, 0, 1, 1, 0, 0, 1, 0] * 3
    halves = []
    for b in bits:
        halves += [0, 1] if b else [1, 0]
    model.samples = _ook(50, [0, 1, 0, 1, 0, 1] + halves + [0, 1, 0, 1])
    src.tick()
    p = PLOTS.get("Logic")(src, decode="manchester", average=5)
    r = dict(p.update().readout)
    assert r["Errors"] == "0" and "Half bit" in r
    flipped = PLOTS.get("Logic")(src, decode="manchester", average=5, rising_one=False)
    assert dict(flipped.update().readout)["Errors"] == "0"
    none = PLOTS.get("Logic")(src, decode="none", average=5, invert=True)
    assert none.update().table is None


def test_scope_measures_the_newest_sweep_like_a_scope_does():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    t = np.arange(20_000) / 1e6
    square = np.where((t * 10e3) % 1.0 < 0.3, 1.0, -1.0)        # 10 kHz, 30 % duty, between -1 and 1
    model.samples = square.astype(np.complex64)
    src.tick()
    p = PLOTS.get("Scope")(src, channel="I", time_div="50u", measure=True, trig_level=0.0)
    r = dict(p.update().readout)
    assert "pp 2" in r["I levels"] and "mean -0.39" in r["I levels"]
    assert r["I timing"].startswith("10.") and "duty 30" in r["I timing"] and "rise" in r["I edges"]
    off = PLOTS.get("Scope")(src, channel="I", time_div="50u")
    assert "I levels" not in dict(off.update().readout)

class _Loop:
    """A radio that transmits: what is sent comes back through `path`, a function of the burst's spectrum and frequencies, after
    `lag` samples, with noise"""
    RADIO = True
    def __init__(self, fs, lag=37, path=lambda f: np.ones_like(f, dtype=complex), noise=1e-4):
        self.fs, self.lag, self.path, self.noise = fs, lag, path, noise
        self.sent = 0
    def can_transmit(self):
        return True
    def stimulate(self, burst, tail=0.01, clean=False):
        self.sent += 1
        pad = np.zeros(len(burst) + 4096, np.complex128)
        pad[:len(burst)] = burst
        f = np.fft.fftfreq(len(pad), 1 / self.fs)
        y = np.fft.ifft(np.fft.fft(pad) * self.path(f))
        y = np.concatenate([np.zeros(self.lag), y])
        y = y + self.noise * (np.random.default_rng(self.sent).standard_normal(len(y)) + 1j * np.random.default_rng(99).standard_normal(len(y)))
        return y.astype(np.complex64), None

def _network(path, **kw):
    model = FakeModel(fs=1e6, nfft=1024)
    model.sink = _Loop(1e6, path=path)
    src = Source(model)
    return PLOTS.get("Network")(src, transmit=True, duration=4.0, **kw), src

def test_network_needs_allow_and_the_transmit_setting_before_it_sends():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Network")(src, transmit=True)
    assert "needs a live radio" in dict(p.update().readout)["Network"]
    model.sink = _Loop(1e6)
    src = Source(model)
    p = PLOTS.get("Network")(src)
    assert "transmit is off" in dict(p.update().readout)["Network"] and model.sink.sent == 0

def test_network_reads_the_gain_and_delay_of_what_is_between():
    # 6 dB down, and a 20 us delay on top of the radio's 37 samples
    p, src = _network(lambda f: 0.5 * np.exp(-2j * np.pi * f * 20e-6))
    frame = p.update()
    r = dict(frame.readout)
    assert float(r["Gain"].split()[0]) == pytest.approx(-6.02, abs=0.2)
    assert float(r["Coherence"].split()[0]) > 0.95
    gd = frame.axes[1].traces[0].y
    assert abs(np.median(gd)) < 500 and float(r["Delay"].split()[0]) == pytest.approx(57.0) # ns beyond the bulk, which is aligned out: 20 us and the radio's 37 samples, in us
    frame.to_dict()

def test_network_finds_a_reflection_at_its_distance_once_calibrated():
    # the standards are at the reference plane (here 1 us down the line); the device is a further 4 us of line out (the band, 0.8 MHz,
    # resolves 120 m): its reflection is at vf * c * 4 us / 2 from the plane
    vf, extra = 0.66, 4e-6
    want = vf * 299_792_458.0 * extra / 2
    state = {"g": 0.0, "d": 0.0}
    p, src = _network(lambda f: state["g"] * np.exp(-2j * np.pi * f * (1e-6 + state["d"])), vf=vf, mode="S11 reflection")
    for std, g in (("short", -1.0), ("open", 1.0), ("load", 0.0)):
        state["g"] = g
        p.set("standard", std)
        p.update()
    assert "not calibrated" not in dict(p.update().readout)["Calibration"] # the last standard measured last: all three kept
    state["g"], state["d"] = 0.3, extra
    p.set("standard", "measure")
    frame = p.update()
    r = dict(frame.readout)
    assert r["Calibration"] == "short, open and load"
    m, d = r["Reflection 1"].split(" at ")
    assert float(m) == pytest.approx(0.3, abs=0.05) and float(d.split()[0]) == pytest.approx(want, abs=15)
    p.set("standard", "clear")
    assert "not calibrated" in dict(p.update().readout)["Calibration"]

def _white_phase_carrier(n, fs, L_db, noise, seed):
    """A carrier at 123 kHz with white phase noise of L dBc/Hz, and two receivers' own noise on it"""
    rng = np.random.default_rng(seed)
    phi = rng.standard_normal(n) * np.sqrt(2 * 10 ** (L_db / 10) * fs / 2)
    x = np.exp(1j * (2 * np.pi * 123e3 * np.arange(n) / fs + phi))
    rx = lambda: (x + noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    return rx(), rx()

def test_phase_noise_by_the_carriers_phase_and_by_two_receivers():
    fs, n = 1e6, 1 << 19
    a, b = _white_phase_carrier(n, fs, -90.0, 0.03, 1)
    def level(plot, model):
        src = Source(model)
        p = PLOTS.get("Phase Noise")(src, pn_nfft=4096, avg_count=10, **plot)
        for i in range(3):
            feed(src, model, a)
            f = p.update()
        ax = f.axes[0]
        m = (ax.traces[0].x > 1e4) & (ax.traces[0].x < 1e5)
        return float(np.mean(ax.traces[0].y[m])), dict(f.readout)
    model = FakeModel(fs=fs, nfft=4096)
    single, r = level({"method": "phase"}, model)
    assert single == pytest.approx(-87.2, abs=0.7) # the oracle's -90 and the receiver's own -90.5 dBc/Hz, added
    assert float(r["Floor"].split()[2]) == pytest.approx(-87.2, abs=1.5) and "123" in r["Carrier"] # the noise in the band, the oscillator's too
    model = FakeModel(fs=fs, nfft=4096)
    model.samples_b = b
    cross, r = level({"method": "cross"}, model)
    assert cross == pytest.approx(-90.0, abs=0.5) # the receivers' noise is not shared, so it averages away
    # the plain spectrum method, for comparison, still runs and has no phase method's readouts
    spec, r = level({}, FakeModel(fs=fs, nfft=4096))
    assert "Method" not in r

def test_phase_noise_cross_needs_a_second_channel():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Phase Noise")(src, method="cross")
    feed(src, model, np.exp(2j * np.pi * 1e5 * np.arange(1 << 16) / 1e6).astype(np.complex64))
    assert "second channel" in dict(p.update().readout)["Cross"]

# --- more spectrogram views --- #
def _burst_blocks(fs=1e6, n=16384, blocks=12):
    """A tone at 100 kHz that is on for blocks 4-6 only, and a steady one at -200 kHz, over noise"""
    rng = np.random.default_rng(3)
    t = np.arange(n) / fs
    for i in range(blocks):
        x = 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) + 0.1 * np.exp(-2j * np.pi * 200e3 * t)
        if 4 <= i <= 6:
            x = x + 0.2 * np.exp(2j * np.pi * 100e3 * t)
        yield x.astype(np.complex64)

def _run(name, **kw):
    model = FakeModel(fs=1e6, nfft=512)
    src = Source(model)
    p = PLOTS.get(name)(src, **kw)
    frames = []
    for x in _burst_blocks():
        feed(src, model, x)
        frames.append(p.update())
    return p, frames

def test_spectrogram_slices_cut_the_row_and_the_column():
    p, frames = _run("Spectrogram Slices", cut_freq="100k", time_cursor="0")
    frame = frames[-1]
    assert len(frame.axes) == 3 and frame.axes[0].image is not None
    row, col = frame.axes[1].traces[0], frame.axes[2].traces[0]
    f = row.x
    assert abs(f[np.argmax(row.y)] + 200e3) < 3e3 # the steady tone is the strongest in the newest row
    assert col.y.max() - col.y.min() > 15 # the burst at 100 kHz stands out of its column
    r = dict(frame.readout)
    assert "99.6" in r["Cut"] and frame.axes[0].markers and frame.axes[1].markers[0].kind == "vline"
    frame.to_dict()

def test_delta_spectrogram_shows_what_appeared_and_what_went():
    p, frames = _run("Delta Spectrogram")
    d = np.asarray(p._rows, dtype=np.float32)
    k = int(np.argmin(np.abs(np.asarray(p.bin_freqs(d.shape[1])) - 100e3)))
    col = d[:, k] # oldest first: blocks 1..11 deltas; the burst on (block 4) is up, off (block 7) is down
    assert col.max() > 15 and col.min() < -15 and np.abs(col).argmax() in (np.argmax(col), np.argmin(col))
    steady = d[:, int(np.argmin(np.abs(np.asarray(p.bin_freqs(d.shape[1])) + 200e3)))]
    assert np.abs(steady[2:]).max() < 6 # a steady tone does not change
    frames[-1].to_dict()
    ref, _ = _run("Delta Spectrogram", against="reference")
    with pytest.raises(ValueError):
        PLOTS.get("Delta Spectrogram")(Source(FakeModel(fs=1e6, nfft=512)), against="reference").act("store reference")
    ref.act("store reference")

def test_decay_spectrogram_keeps_the_burst_fading_and_a_zero_decay_holds_it():
    p, frames = _run("Decay Spectrogram", decay=1000.0)
    q, _ = _run("Decay Spectrogram", decay=0.0)
    freqs = np.asarray(p.bin_freqs(np.asarray(p._rows).shape[1]))
    k = int(np.argmin(np.abs(freqs - 100e3)))
    fading, held = np.asarray(p._rows, dtype=np.float32)[:, k], np.asarray(q._rows, dtype=np.float32)[:, k]
    assert held[-1] > held[0] + 15 and held[-1] > fading[-1] + 10 # held for good, or faded by the end
    assert fading[-1] < fading.max() - 5

def test_occupancy_map_counts_the_share_of_frames_over_the_threshold():
    p, frames = _run("Occupancy Map")
    occ = np.asarray(p._rows, dtype=np.float32)
    freqs = np.asarray(p.bin_freqs(occ.shape[1]))
    steady = occ[:, int(np.argmin(np.abs(freqs + 200e3)))]
    burst = occ[:, int(np.argmin(np.abs(freqs - 100e3)))]
    assert steady.min() > 0.9 and burst.max() > 0.9 and burst.min() < 0.1 and occ.max() <= 1.0
    r = dict(frames[-1].readout)
    assert "median" in r["Threshold"] and "%" in r["Occupied"]
    fixed, _ = _run("Occupancy Map", threshold="-200")
    assert np.asarray(fixed._rows, dtype=np.float32).min() > 0.99

def test_peak_track_follows_a_drifting_carrier_and_lists_peaks():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Peak Track")(src, peaks=2)
    rng = np.random.default_rng(5)
    n = 16384
    t = np.arange(n) / 1e6
    for i in range(10):
        f1 = 100e3 + 5e3 * i # drifts up 5 kHz a block
        x = 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n)) + 0.2 * np.exp(2j * np.pi * f1 * t) + 0.05 * np.exp(-2j * np.pi * 300e3 * t)
        feed(src, model, x.astype(np.complex64))
        frame = p.update()
    f_track = next(tr for tr in frame.axes[0].traces if tr.name == "f1")
    assert len(f_track.y) == 10 and np.all(np.diff(f_track.y) > 4e3) and abs(f_track.y[-1] - 145e3) < 1e3
    assert frame.axes[1].ylabel == "Level (dB)" and frame.table.rows and frame.table.rows[0].cells[0] == "now"
    assert abs(float(dict(frame.readout)["Peaks now"]) - 2) < 0.5
    frame.to_dict()

def test_cepstrum_finds_an_echos_delay_and_the_modulation_spectrum_a_rate():
    fs, n = 1e6, 1 << 16
    rng = np.random.default_rng(6)
    noise = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)
    echo = noise + 0.7 * np.roll(noise, 50) # an echo 50 us late
    model = FakeModel(fs=fs, nfft=2048)
    src = Source(model)
    p = PLOTS.get("Cepstrum")(src)
    feed(src, model, echo)
    r = dict(p.update().readout)
    assert abs(float(r["Peak 1"].split()[0]) - 50.0) < 1.0 and "kHz" in r["Peak 1"] # 50 us: a 20 kHz ripple in the spectrum
    t = np.arange(n) / fs
    am = ((1 + 0.5 * np.cos(2 * np.pi * 2e3 * t)) * np.exp(2j * np.pi * 100e3 * t)).astype(np.complex64)
    q = PLOTS.get("Cepstrum")(src, mode="modulation")
    feed(src, model, am)
    frame = q.update()
    r = dict(frame.readout)
    assert abs(float(r["Peak 1"].split()[0]) - 2.0) < 0.1 and "kHz" in r["Peak 1"]
    assert frame.axes[0].markers[0].label == "1" and abs(frame.axes[0].markers[0].x - 2e3) < 100 # the peaks are marked
    depth = float(r["Peak 1"].split("depth ")[1].split("%")[0])
    assert 70 < depth < 110 # a 50 % amplitude modulation is a power ripple of 2m / (1 + m^2 / 2) of the mean: 0.89
    banded = PLOTS.get("Cepstrum")(src, mode="modulation", band_center="100k", band_width="20k")
    feed(src, model, am)
    assert banded.update().readout

def test_3d_spectrogram_guides_draw_a_ridge_a_track_and_a_plane():
    model = FakeModel(fs=1e6, nfft=512)
    src = Source(model)
    p = PLOTS.get("3D Spectrogram")(src, ridge=True, shadow=True, plane="-60")
    for x in _burst_blocks():
        feed(src, model, x)
        frame = p.update()
    names = [t.name for t in frame.axes[0].traces]
    assert {"ridge", "track"} <= set(names) and sum(n.startswith("pf") for n in names) == 5 and sum(n.startswith("pa") for n in names) == 5
    ridge = next(t for t in frame.axes[0].traces if t.name == "ridge")
    rows = [t for t in frame.axes[0].traces if t.name.startswith("r") and t.name[1:].isdigit()]
    assert np.all(ridge.z >= np.minimum.reduce([r.z for r in rows]) - 1e-6) and ridge.z.max() >= max(r.z.max() for r in rows) - 1e-6
    track = next(t for t in frame.axes[0].traces if t.name == "track")
    assert np.all(np.abs(track.x + 200e3) < 12e3) or np.any(np.abs(track.x - 100e3) < 12e3) # the strongest bin: the steady tone or the burst
    assert "Over plane" in dict(frame.readout)
    frame.to_dict()
    plain = PLOTS.get("3D Spectrogram")(src)
    feed(src, model, x)
    assert not any(t.name in ("ridge", "track") or t.name.startswith("p") for t in plain.update().axes[0].traces)
    with pytest.raises(ValueError):
        PLOTS.get("3D Spectrogram")(src, plane="high")

def test_phase_noise_trend_follows_the_integrated_noise_block_by_block():
    fs, n = 1e6, 1 << 17
    model = FakeModel(fs=fs, nfft=4096)
    src = Source(model)
    p = PLOTS.get("Phase Noise")(src, method="phase", trend=True, avg_count=1, pn_nfft=2048)
    for i, level in enumerate((-100.0, -100.0, -80.0, -80.0)): # the oscillator gets 20 dB noisier
        a, _ = _white_phase_carrier(n, fs, level, 0.001, i)
        feed(src, model, a)
        frame = p.update()
    assert len(frame.axes) == 2 and frame.axes[1].ylabel == "Integrated (deg rms)"
    v = frame.axes[1].traces[0].y
    assert len(v) == 4 and v[-1] > 5 * v[0]  # 20 dB is 10 times the rms; the running average of a few blocks keeps it from the full ten
    assert "Trend" in dict(frame.readout)
    feed(src, model, a)
    p.update()
    p.update()  # a redraw of the same block adds nothing
    assert len(p._trend) == 5

def test_network_polar_and_smith_chart_views():
    from pyspecan.measure import network as nw
    # the chart's curves: every point of a resistance circle and a reactance arc lies inside the unit circle
    for curve, re, im in nw.smith_grid():
        ok = np.isfinite(re)
        assert np.all(re[ok] ** 2 + im[ok] ** 2 <= 1 + 1e-6), curve
    z = nw.impedance(np.array([0.0, -1.0, 1.0 / 3.0]), 50.0)
    assert z[0] == pytest.approx(50) and abs(z[1]) < 1e-9 and z[2] == pytest.approx(100)
    p, src = _network(lambda f: 0.5 * np.exp(-2j * np.pi * f * 5e-6), mode="S21 polar")
    frame = p.update()
    assert frame.axes[0].square and [t.name for t in frame.axes[0].traces] == ["circle", "S21"]
    frame.to_dict()
    state = {"g": 0.0}
    p, src = _network(lambda f: state["g"] * np.exp(-2j * np.pi * f * 1e-6) + 0j, mode="S11 Smith chart")
    for std, g in (("short", -1.0), ("open", 1.0), ("load", 0.0)):
        state["g"] = g
        p.set("standard", std)
        p.update()
    state["g"] = 1 / 3 # a 100 ohm load in a 50 ohm line: a reflection of one third, with no delay beyond the plane's
    p.set("standard", "measure")
    frame = p.update()
    r = dict(frame.readout)
    assert r["Calibration"] == "short, open and load" and "S11" in [t.name for t in frame.axes[0].traces]
    assert float(r["Middle"].split(": ")[1].split()[0]) == pytest.approx(100.0, rel=0.1)
    assert "VSWR" in r and float(r["VSWR"].split()[0]) == pytest.approx(2.0, rel=0.1)
    frame.to_dict()

@pytest.mark.parametrize("name", ["3D Spectrogram", "Surface Spectrogram", "IQ 3D"])
def test_3d_plots_name_a_camera_the_views_turn_to(name):
    from pyspecan.plots.frame import CAMERAS
    from pyspecan.plots.settings import SETTING_CAMERA
    assert SETTING_CAMERA.options == tuple(CAMERAS) and CAMERAS["default"] == (-60.0, 28.0)
    model = FakeModel(fs=1e6, nfft=512)
    src = Source(model)
    p = PLOTS.get(name)(src)
    for x in _burst_blocks(blocks=3):
        feed(src, model, x)
        frame = p.update()
    assert frame.axes[0].camera == "default" and frame.to_dict()["axes"][0]["camera"] == "default"
    p.set("camera", "top")
    feed(src, model, x)
    assert p.update().axes[0].camera == "top"
    with pytest.raises(ValueError):
        p.set("camera", "underneath")

def test_iq_quality_reads_imbalance_dc_image_and_leakage():
    fs, n = 1e6, 1 << 16
    rng = np.random.default_rng(8)
    g, ph = 10 ** (0.5 / 20), np.radians(3)
    def skew(s):
        return (s.real + 1j * g * (s.imag * np.cos(ph) + s.real * np.sin(ph)) + (0.01 + 0.02j)).astype(np.complex64)
    noise = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    model = FakeModel(fs=fs, nfft=1024)
    src = Source(model)
    p = PLOTS.get("IQ Quality")(src)
    feed(src, model, skew(noise))
    r = dict(p.update().readout)
    assert abs(float(r["Gain imbalance"].split()[0]) - 0.5) < 0.25 and abs(float(r["Phase imbalance"].split()[0]) - 3) < 0.8
    assert 24 < float(r["Image rejection"].split()[0]) < 30 and r["DC offset"].startswith("+0.0")
    t = np.arange(n)
    q = PLOTS.get("IQ Quality")(src, mode="tone")
    feed(src, model, skew(np.exp(2j * np.pi * 0.1 * t)))
    frame = q.update()
    r = dict(frame.readout)
    assert abs(float(r["Image"].split()[0]) + 28.2) < 0.5 and float(r["LO leakage"].split()[0]) < -30
    assert {m.label for m in frame.axes[0].markers} >= {"DC", "tone", "image"}

def test_channel_occupancy_counts_the_share_of_frames_a_channel_is_busy():
    rng = np.random.default_rng(3)
    def noise():
        return (0.05 * (rng.standard_normal(2048) + 1j * rng.standard_normal(2048))).astype(np.complex64)
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    p = PLOTS.get("Channel Occupancy")(src)
    t = np.arange(2048)
    on = (np.exp(2j * np.pi * 0.09375 * t) + noise()).astype(np.complex64) # the centre of channel 9 of 16
    for block in (noise(), on, noise(), on):
        feed(src, model, block)
        frame = p.update()
    duty = frame.axes[0].traces[0].y
    assert len(duty) == 16 and int(np.argmax(duty)) == 9 and 35 < duty[9] < 65 and np.delete(duty, [9, 10]).max() < 10 # 10: the window's skirt
    assert len(frame.table.rows) == 16 and dict(frame.readout)["Busiest"].endswith("%")
    wide = PLOTS.get("Channel Occupancy")(src, channel_width="250k")
    feed(src, model, on)
    assert len(wide.update().axes[0].traces[0].y) == 4

def test_floor_trend_follows_a_drifting_floor():
    rng = np.random.default_rng(4)
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    p = PLOTS.get("Floor Trend")(src)
    for i in range(12):
        gain = 1.0 + 0.1 * i # the noise rises 20 * log10(2.1) dB over the run
        feed(src, model, (gain * 0.05 * (rng.standard_normal(2048) + 1j * rng.standard_normal(2048)) + 0j).astype(np.complex64))
        frame = p.update()
    r = dict(frame.readout)
    assert [t.name for t in frame.axes[0].traces] == ["peak", "median", "floor"] and len(frame.axes[0].traces[0].y) == 12
    assert "needs" in r["Floor drift"] # twelve short blocks are not a span to fit a drift over
    p._log = type(p._log)(((t_ * 1e4, *rest) for t_, *rest in p._log), maxlen=p._log.maxlen) # the same blocks spread over minutes
    p._t *= 1e4
    assert float(dict(p.render().readout)["Floor drift"].split()[0]) > 0

def test_modulation_map_finds_the_rate_a_signal_is_keyed_at():
    rng = np.random.default_rng(5)
    n = 1 << 15
    t = np.arange(n)
    key = (np.sin(2 * np.pi * t / 2048) > 0) # on and off, 1 / 2048 of the sample rate
    x = (key * np.exp(2j * np.pi * 0.2 * t) + 0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    p = PLOTS.get("Modulation Map")(src)
    feed(src, model, x)
    frame = p.update()
    assert frame.axes[0].image is not None
    r = dict(frame.readout)["Strongest"]
    assert "varies at" in r and "488" in r.split("varies at")[1] # 1 MHz / 2048 = 488 Hz, in the readout's own unit

def test_spur_finder_lists_the_line_that_is_always_there_and_not_the_one_that_comes_and_goes():
    rng = np.random.default_rng(6)
    t = np.arange(4096)
    model = FakeModel(fs=1e6, nfft=512)
    src = Source(model)
    p = PLOTS.get("Spur Finder")(src)
    for i in range(10):
        x = rng.standard_normal(4096) + 1j * rng.standard_normal(4096)
        x = x * 0.1 + 0.5 * np.exp(2j * np.pi * 0.25 * t) # a line at +250 kHz, always there
        if i % 2:
            x = x + 0.5 * np.exp(2j * np.pi * -0.25 * t) # one at -250 kHz in every other block
        feed(src, model, x.astype(np.complex64))
        frame = p.update()
    rows = frame.table.rows
    assert len(rows) == 1 and rows[0].cells[2] == "100%" and abs(float(rows[0].cells[0].split()[0]) - 250) < 5
    assert dict(frame.readout)["Blocks"] == "10" and len(frame.axes) == 2

def test_spectrogram_slices_cuts_can_be_dragged():
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    p = PLOTS.get("Spectrogram Slices")(src)
    for i in range(6):
        feed(src, model, tone(512, seed=i))
        frame = p.update()
    edits = {m.edit for a in frame.axes for m in a.markers}
    assert edits == {"cut_freq", "time_cursor"}
    p.set("cut_freq", "100125.5") # what a drag sends: a number, which the text settings take
    p.set("time_cursor", "0.0021")
    assert p.update() is not None

def test_spectral_kurtosis_marks_the_bursty_signal_and_not_the_steady_one():
    rng = np.random.default_rng(7)
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    p = PLOTS.get("Spectral Kurtosis")(src, blocks=4)
    n = 64 * 64
    t = np.arange(n)
    for i in range(4):
        x = 0.05 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        x = x + np.exp(2j * np.pi * -0.25 * t) # steady at -250 kHz
        gate = np.repeat(rng.random(64) < 0.15, 64)
        x = x + gate * np.exp(2j * np.pi * 0.25 * t) # bursts at +250 kHz, on in about 15 % of the frames
        feed(src, model, x.astype(np.complex64))
        frame = p.update()
    sk, f = frame.axes[1].traces[0].y, frame.axes[1].traces[0].x
    up = int(np.argmin(np.abs(f - (src.cf + 250e3))))
    down = int(np.argmin(np.abs(f - (src.cf - 250e3))))
    assert sk[up] > 3 and sk[down] < 0 # the burst stands out, the tone is -1 or so
    r = dict(frame.readout)
    assert int(r["Impulsive bins"].split()[0]) >= 1 and frame.axes[1].bands and "250" in r["Most impulsive"]

def test_cross_delay_reads_the_delay_between_two_receivers():
    rng = np.random.default_rng(5)
    n = 1 << 14
    a = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    b = np.fft.ifft(np.fft.fft(a) * np.exp(-2j * np.pi * np.fft.fftfreq(n) * 1.0)) # one sample late: a microsecond at 1 MS/s
    model = FakeModel(fs=1e6, nfft=256)
    src = Source(model)
    p = PLOTS.get("Cross Delay")(src, spacing=600.0)
    assert "second" in dict(p.update().readout)["Cross delay"] if p.update() is not None else True
    model.samples_b = b.astype(np.complex64)
    feed(src, model, a.astype(np.complex64))
    frame = p.update()
    r = dict(frame.readout)
    assert abs(float(r["Delay"].split()[0]) - 1.0) < 0.05 and "after" in r["Delay"]
    assert abs(float(r["Angle of arrival"].split()[0]) - 30.0) < 1.0 and abs(float(r["Path difference"].split()[0]) - 299.8) < 10
    assert frame.axes[0].markers[0].label == "peak"

def test_the_time_cursor_is_shared_by_slices_peak_track_and_floor_trend():
    from pyspecan.plots.settings import GLOBAL_SETTINGS, age_text
    assert any(s.key == "time_cursor" for s in GLOBAL_SETTINGS) and age_text("-0.25") == "0.25" and age_text("") == ""
    model = FakeModel(fs=1e6, nfft=64)
    src = Source(model)
    plots = {n: PLOTS.get(n)(src) for n in ("Spectrogram Slices", "Peak Track", "Floor Trend")}
    for i in range(10):
        feed(src, model, tone(1024, seed=i))
        frames = {n: p.update() for n, p in plots.items()}
    for n, frame in frames.items():
        assert any(m.edit == "time_cursor" for a in frame.axes for m in a.markers), n
    for p in plots.values():
        p.set("time_cursor", "0.004") # one setting for all of them
    frames = {n: p.update() for n, p in plots.items()}
    assert "ago" in dict(frames["Floor Trend"].readout)["Cursor"] and "ago" in dict(frames["Peak Track"].readout)["Cursor"]
    assert frames["Floor Trend"].axes[0].markers[0].x == pytest.approx(-0.004, abs=1e-6)


# --- the PSD's other triggers, density, settling, multicarrier ACLR --- #
def _trig_psd(src, **kw):
    return PLOTS.get("PSD")(src, unit="dBFS", vbw=0, window="rect", **kw)

def test_time_qualified_mask_trigger_wants_the_event_to_last():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    mask = "-400k:-60, 400k:-60"
    p = _trig_psd(src, trig_mode="mask", mask=mask, trig_min="2m") # a frame is 1.024 ms: two in a row
    model.samples = _hits(hit_frames=(2, 5))
    src.tick()
    r = dict(p.update().readout)
    assert r["Mask"].startswith("waiting: none of 8") and "none for 2 ms" in r["Min duration"] and not p.fired
    model.samples = _hits(hit_frames=(2, 3, 4))
    src.tick()
    f = p.update()
    r = dict(f.readout)
    assert r["Mask"].startswith("3 of 8 frames break it") and r["Min duration"].startswith("3 of 3 frames last 2 ms") and p.fired
    # an event cut by the end of a block counts from its first frame on
    q = _trig_psd(src, trig_mode="mask", mask=mask, trig_min="2m")
    model.samples = _hits(hit_frames=(7,))
    src.tick()
    assert q.update() is not None and not q.fired
    model.samples = _hits(hit_frames=(0,))
    src.tick()
    q.update()
    assert q.fired and dict(q.update().readout)["Mask"].startswith("1 of 8 frames break it") # the frame of this block
    f.to_dict()

def test_periodic_trigger_takes_a_frame_every_period():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = _trig_psd(src, trig_mode="periodic")
    model.samples = _hits()
    src.tick()
    assert dict(p.update().readout)["Periodic"] == "set the period" and not p.fired
    p = _trig_psd(src, trig_mode="periodic", trig_period="4.096m") # four frames: one at 0 and one at 4096 of the 8192
    src.tick()
    f = p.update()
    assert dict(f.readout)["Periodic"].startswith("2 frames, one every 4.096 ms") and p.fired
    src.tick() # the period goes on from the block
    assert p.update() is not None

def test_edge_trigger_fires_where_the_level_at_a_frequency_crosses():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    kw = dict(trig_mode="edge", edge_freq="100k", edge_bw="20k", edge_level=-40.0)
    rising = _trig_psd(src, **kw)
    falling = _trig_psd(src, edge_slope="falling", **kw)
    elsewhere = _trig_psd(src, **{**kw, "edge_freq": "300k"})
    model.samples = _hits() # the tone is in frames 2 and 5
    src.tick()
    f = rising.update()
    assert dict(f.readout)["Edge"].startswith("2 of 8 frames cross -40 dBFS rising at 100 kHz") and rising.fired
    assert "edge" in [t.name for t in f.axes[0].traces]
    assert dict(falling.update().readout)["Edge"].startswith("2 of 8 frames cross -40 dBFS falling")
    assert dict(elsewhere.update().readout)["Edge"].startswith("waiting: none of 8") and not elsewhere.fired
    model.samples = _hits(hit_frames=(7,)) # still over at the block's end ...
    src.tick()
    rising.update()
    model.samples = _hits(hit_frames=(0,)) # ... so the next block's first frame is no new edge
    src.tick()
    assert rising.update() is not None and dict(rising.update().readout)["Edge"].startswith("waiting")
    f.to_dict()

def test_density_trigger_and_the_persistence_readout():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    box = dict(dens_freq="100k", dens_bw="20k", dens_lo=-40.0, dens_hi=0.0)
    p = _trig_psd(src, trig_mode="density", dens_pct=10.0, **box)
    never = _trig_psd(src, trig_mode="density", dens_pct=90.0, **box)
    under = _trig_psd(src, trig_mode="density", dens_pct=90.0, dens_when="under", **box)
    nobox = _trig_psd(src, trig_mode="density")
    pst = PLOTS.get("Persistence")(src, unit="dBFS", **box)
    model.samples = _hits()
    src.tick()
    f = p.update()
    r = dict(f.readout)
    assert "frames pass through the box" in r["Density"] and r["Trigger"] == "density at least 10%: on" and p.fired
    assert "density box" in [t.name for t in f.axes[0].traces]
    assert dict(never.update().readout)["Trigger"].endswith("waiting") and not never.fired
    assert under.update() is not None and under.fired # a quiet box: the tone is in a few of the frames
    assert dict(nobox.update().readout)["Density"] == "set the box: Box freq"
    g = pst.update()
    assert "% of" in dict(g.readout)["Density"] and "density box" in [t.name for t in g.axes[0].traces]
    pst.set("dens_freq", "")
    assert "Density" not in dict(pst.update().readout)
    f.to_dict()

def test_frequency_vs_time_reads_the_settling_time():
    fs, tau = 1000.0, 20.0
    model = FakeModel(fs=fs, nfft=64)
    src = Source(model)
    k = np.arange(2000)
    f = np.where(k < 200, 0.0, 100.0 * (1 - np.exp(-(k - 200) / tau)))
    feed(src, model, np.exp(2j * np.pi * np.cumsum(f) / fs).astype(np.complex64))
    p = PLOTS.get("Frequency vs Time")(src, count=2000, settle_tol="5", settle_phase=5.0)
    frame = p.update()
    r = dict(frame.readout)
    assert r["Settling"].startswith("58 ms") and "within 5 Hz of 100 Hz" in r["Settling"] # about 3 tau (ms)
    assert "within 5 deg" in r["Phase settling"]
    assert {m.label for m in frame.axes[0].markers} >= {"step", "settled"}
    off = PLOTS.get("Frequency vs Time")(src, count=2000)
    assert "Settling" not in dict(off.update().readout)
    quiet = PLOTS.get("Frequency vs Time")(src, count=100, settle_tol="5")
    assert dict(quiet.update().readout)["Settling"].startswith("no step")
    frame.to_dict()

def test_multicarrier_aclr_marker_reads_the_adjacent_channel_against_all_carriers():
    fs = 4000.0
    model = FakeModel(fs=fs, nfft=2048)
    src = Source(model)
    t = np.arange(8192)
    x = sum(0.5 * np.exp(2j * np.pi * (c / fs) * t) for c in (-300, 0, 300)) + 0.05 * np.exp(2j * np.pi * (600 / fs) * t)
    plot = PLOTS.get("PSD")(src, unit="dBFS", window="flattop", vbw=0)
    plot.markers.add("acpr", freq="0", bw="100", carriers=3, spacing="300", offsets="300", adj_bw="100")
    feed(src, model, x.astype(np.complex64))
    rows = {r[2]: r[3] for r in _table(plot.update())["M1"][1:]}
    assert "carrier 2 " in " ".join(rows) or any(k.startswith("carrier 2") for k in rows)
    assert float(rows["+300 Hz"].split()[0]) == pytest.approx(10 * np.log10(0.05**2 / (3 * 0.5**2)), abs=0.5) # -24.8 dB
    assert float(rows["-300 Hz"].split()[0]) < -60 # nothing under the outermost carrier


class _GHzModel(FakeModel):
    def get_cf(self):
        return 1e9

def _pair(angle, spacing=0.14, offset=0.0, n=1024, frames=8, seed=0):
    """Two receivers' blocks of a tone at the bin 100 from `angle` (degrees off broadside), the second with a phase of its own"""
    rng = np.random.default_rng(seed)
    t = np.arange(n * frames)
    noise = lambda: 1e-3 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))  # noqa: E731
    tone = 0.1 * np.exp(2j * np.pi * 100 / n * t)
    phi = 2 * np.pi * (1e9 + 100 * 1e6 / n) * spacing * np.sin(np.radians(angle)) / 299_792_458.0
    return (tone + noise()).astype(np.complex64), (tone * np.exp(-1j * phi + 1j * np.radians(offset)) + noise()).astype(np.complex64)

def test_bearing_plot_reads_the_direction_and_calibrates():
    model = _GHzModel(fs=1e6, nfft=1024)
    src = Source(model)
    p = PLOTS.get("Bearing")(src)
    model.samples = _pair(0.0)[0]
    src.tick()
    assert "needs a second receiver" in dict(p.update().readout)["Bearing"]
    p.set("spacing", 0.14)
    a, b = _pair(25.0)
    model.samples, model.samples_b = a, b
    src.tick()
    f = p.update()
    r = dict(f.readout)
    assert p.bearing == pytest.approx(25.0, abs=1.5) and r["Bearing"].startswith("+25.") and "Ambiguous" not in r
    assert len(f.axes) == 2 and f.axes[1].image is not None and f.axes[0].markers[0].label.startswith("+25.")
    src.tick()
    assert len(p.update().axes[1].image.data) == 2 # a scan a block
    # the second receiver has a phase of its own: calibrate on a signal straight ahead
    off = PLOTS.get("Bearing")(src, spacing=0.14, history=0)
    model.samples, model.samples_b = _pair(0.0, offset=40.0)
    src.tick()
    off.update()
    assert abs(off.bearing) > 10
    off.act("calibrate")
    assert off.phase_offset == pytest.approx(40.0, abs=1.5)
    model.samples, model.samples_b = _pair(-30.0, offset=40.0, seed=2)
    src.tick()
    assert off.update() is not None and off.bearing == pytest.approx(-30.0, abs=1.5) and len(off.update().axes) == 1
    fresh = PLOTS.get("Bearing")(src, spacing=0.14)
    with pytest.raises(ValueError):
        fresh.act("calibrate")
    f.to_dict()

def test_bearing_plot_says_when_it_cannot_tell():
    model = _GHzModel(fs=1e6, nfft=1024)
    src = Source(model)
    model.samples, model.samples_b = _pair(20.0)
    src.tick()
    assert "set the antenna spacing" in dict(PLOTS.get("Bearing")(src).update().readout)["Bearing"]
    wide = PLOTS.get("Bearing")(src, spacing=0.6)
    assert "wavelengths" in dict(wide.update().readout)["Ambiguous"]
    away = PLOTS.get("Bearing")(src, spacing=0.14, freq="1.0003G", bw="10k")
    assert "no bin stands" in dict(away.update().readout)["Bearing"]
    quiet = PLOTS.get("Bearing")(src, spacing=0.14, snr=100.0)
    assert "no bin stands 100 dB" in dict(quiet.update().readout)["Bearing"]

def test_a_plot_names_the_settings_its_mode_does_not_use():
    model = FakeModel(fs=1000.0, nfft=256)
    p = PLOTS.get("PSD")(Source(model), trig_mode="free run")
    off = p.inactive()
    assert off["mask"].startswith("Used when Trigger is "), off
    assert "edge_level" in off
    p.set("trig_mode", "edge")
    assert "edge_level" not in p.inactive() and "mask" in p.inactive()

def test_a_plot_says_what_rbw_it_was_asked_for_and_got():
    from pyspecan.utils.notes import asked_note
    assert asked_note(3000, 3050) is None and asked_note(3000, 3500, lambda v: f"{v:g}") == "asked 3000, got 3500"
    assert asked_note("x", 1) is None and asked_note(0, 5) is None
    model = FakeModel(fs=1000.0, nfft=256)
    p = PLOTS.get("PSD")(Source(model), rbw="auto")
    assert p.notes() == {}
    p.set("rbw", "37")
    assert p.notes()["rbw"].startswith("asked 37 Hz, got "), p.notes()
    assert "(asked 37 Hz)" in dict(p.rbw_readout())["RBW"]

def test_a_sweep_is_taken_in_turns_between_the_blocks_the_other_plots_draw():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    taken = []
    def sweep(freqs, count, offset=0.0):
        taken.append(list(freqs))
        return [(f, np.ones(count, dtype=np.complex64)) for f in freqs]
    src.can_sweep = lambda: True # type: ignore
    src.sweep = sweep            # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    p = PLOTS.get("Sweep")(src, start="0", stop="6000", steps=2, frames=1)
    total = sum(len(t) for t in (lambda j: [j["work"]])(p.start_job()))
    assert total > 4
    def block(n):
        src.seq = n
        return p.update()
    frames, n, seen = [], 0, []
    p.company = False  # alone: the whole sweep at once, on the first block
    assert block(1) is not None and sum(len(t) for t in taken) == total
    taken.clear()
    p.reset()
    p.company = True   # with other plots: two steps a turn, every other block
    while not frames and n < 40:
        n += 1
        f = block(n)
        if f is not None and "Progress" in dict(f.readout):
            seen.append(dict(f.readout)["Progress"])   # how far it has got, after each turn
        elif f is not None:
            frames.append(f)
    assert sum(len(t) for t in taken) == total and all(len(t) <= 2 for t in taken)
    assert n == 2 * len(taken) - 1   # a turn, a block for the others, a turn...
    assert seen and seen[0].startswith("2/") and "%" in seen[0]
    assert any(len(t.y) for t in frames[0].axes[0].traces)  # and the whole sweep's frame has no progress left in it
    calls = sum(len(t) for t in taken)
    again = p.update()               # that block drawn again (a marker moved while stopped): a frame, from what it measured
    assert again is not None and "Progress" not in dict(again.readout) and sum(len(t) for t in taken) == calls

def test_a_sweep_spectrogram_shows_a_spectrogram_while_it_sweeps():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    src.can_sweep = lambda: True  # type: ignore
    src.sweep = lambda freqs, count, offset=0.0: [(f, np.ones(count, dtype=np.complex64)) for f in freqs]  # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    p = PLOTS.get("Sweep Spectrogram")(src, start="0", stop="6000", steps=2, frames=1)
    p.company = True
    n = 0
    def block():
        nonlocal n
        n += 1
        src.seq = n
        return p.update()
    first = block()
    ax = first.axes[0]
    assert dict(first.readout)["Progress"].startswith("2/") and not ax.traces and ax.ylabel == "time"
    assert ax.image is not None and len(ax.image.data) == 1 and ax.image.partial   # the row so far, a stand-in
    whole = None
    while whole is None or "Progress" in dict(whole.readout):
        whole = block()
        assert n < 60
    assert whole.axes[0].image is not None and len(whole.axes[0].image.data) == 1 and not whole.axes[0].image.partial   # the real row, which takes the stand-in's place
    for _ in range(4): # the next sweep: the history it has, and the row so far on top
        f = block()
        if f is not None and "Progress" in dict(f.readout):
            im = f.axes[0].image
            assert im is not None and len(im.data) == 1 and im.partial and not im.clear   # one row, on the history
            f = block()
            assert f is None or dict(f.readout).get("Progress") is None or f.axes[0].image.partial   # still a stand-in
            break
    else:
        raise AssertionError("no progress frame")

def test_a_sweep_on_another_channel_takes_a_turn_every_block():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    sweeps = []
    def sweep(freqs, count, offset=0.0, aside=False):
        sweeps.append(aside)
        return [(f, np.ones(count, dtype=np.complex64)) for f in freqs]
    src.can_sweep = lambda: True  # type: ignore
    src.sweep = sweep             # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    src.sweep_channel = lambda: None # type: ignore
    p = PLOTS.get("Sweep")(src, start="0", stop="6000", steps=1, frames=1)
    p.company = True
    assert "aside" in p.inactive()                         # a radio whose channels share a tuner: greyed, with why
    src.sweep_channel = lambda: 1    # type: ignore
    assert "aside" not in p.inactive()
    for n in range(1, 4):
        src.seq = n
        p.update()
    assert sweeps == [True, True, True]                    # a turn on every block, on the other channel: the stream is not retuned
    p.set("aside", "streaming channel")
    p.reset()
    sweeps.clear()
    for n in range(10, 14):
        src.seq = n
        p.update()
    assert sweeps == [False, False]                        # on the streaming one: every other block

def test_two_sweeps_take_turns_and_both_show_their_progress():
    from pyspecan.plots.plotset import PlotSet
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    swept = []
    def sweep(freqs, count, offset=0.0, aside=False):
        swept.append(len(freqs))
        return [(f, np.ones(count, dtype=np.complex64)) for f in freqs]
    src.can_sweep = lambda: True  # type: ignore
    src.sweep = sweep             # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    src.sweep_channel = lambda: None # type: ignore
    ps = PlotSet(src)
    a = ps.add("Sweep", start="0", stop="6000", steps=1, frames=1)
    b = ps.add("Sweep Spectrogram", start="0", stop="6000", steps=1, frames=1)
    seen = {a: [], b: []}
    for n in range(1, 9):
        src.seq = n
        for pid, frame in ps.update().items():
            seen[pid].append(dict(frame.readout).get("Progress"))
    assert all(len(v) >= 3 for v in seen.values()) and all(any(p for p in v) for v in seen.values())   # both draw as they go
    assert len(swept) == 8                                                                                # one turn a block, not two

def test_a_sweep_keeps_update_every():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    calls = []
    src.can_sweep = lambda: True  # type: ignore
    src.sweep = lambda freqs, count, offset=0.0, aside=False: calls.append(len(freqs)) or [(f, np.ones(count, dtype=np.complex64)) for f in freqs]  # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    p = PLOTS.get("Sweep")(src, start="0", stop="3000", frames=1, every=2)
    got = []
    for n in range(1, 7):
        src.seq = n
        got.append(p.update() is not None)
    assert got == [True, False, True, False, True, False]   # the heavy plot on every other block, as a plot's "Update every" says

def _swept_source(taken: list):
    """A source with a radio to sweep, on a fake model: `taken` gets the number of steps of each call"""
    src = Source(FakeModel(fs=1000.0, nfft=64))
    src.can_sweep = lambda: True  # type: ignore
    src.sweep = lambda freqs, count, offset=0.0, aside=False: taken.append(len(freqs)) or [(f, np.ones(count, dtype=np.complex64)) for f in freqs]  # type: ignore
    src.swept_clipped = lambda: []   # type: ignore
    src.tune_range = lambda: None    # type: ignore
    src.sweep_channel = lambda: None # type: ignore
    return src

def test_a_stopped_sweep_with_company_sweeps_whole():
    taken: list = []
    src = _swept_source(taken)
    p = PLOTS.get("Sweep")(src, start="0", stop="6000", steps=1, frames=1)
    p.company = True
    src.seq, src.playing = 1, False
    frame = p.update()
    assert frame is not None and "Progress" not in dict(frame.readout) and sum(taken) == len(p.start_job()["work"])

def test_two_sweeps_both_sweep_whatever_update_every_says():
    from pyspecan.plots.plotset import PlotSet
    src = _swept_source([])
    ps = PlotSet(src)
    a = ps.add("Sweep", start="0", stop="3000", frames=1, steps=64, every=2)
    b = ps.add("Sweep", start="0", stop="3000", frames=1, steps=64, every=2)
    seen = {a: 0, b: 0}
    for n in range(1, 17):
        src.seq = n
        for pid in ps.update():
            seen[pid] += 1
    assert seen[a] == seen[b] == 4   # each half of its own turns

def test_a_stand_in_row_is_replaced_by_the_next_one():
    from pyspecan.plots.frame import Scroller
    s = Scroller()
    def push(v, partial=False, clear=False):
        return s.apply(Image(np.full((1, 2), v, dtype=np.uint8), scroll=True, rows=3, partial=partial, clear=clear))[:, 0].tolist()
    assert push(1, clear=True) == [1, 0, 0]
    assert push(2) == [2, 1, 0]
    assert push(3, partial=True) == [3, 2, 1]
    assert push(4, partial=True) == [4, 2, 1]
    assert push(5) == [5, 2, 1]      # the real row over the stand-in
    assert push(6) == [6, 5, 2]      # and pushed down as any other

def test_transmit_is_not_part_of_a_saved_setup():
    from pyspecan.plots.plotset import PlotSet
    ps = PlotSet(Source(FakeModel(fs=1000.0, nfft=64)))
    for name in ("Network", "Loopback"):
        pid = ps.add(name, transmit=True, amplitude=0.05)
        assert ps.get(pid).transmit
    saved = repr(ps.to_spec())
    assert "amplitude" in saved and "transmit" not in saved

def test_a_sweep_in_progress_does_not_repeat_what_the_controller_adds_to_a_readout():
    from pyspecan.controller.base import Controller
    taken: list = []
    src = _swept_source(taken)
    p = PLOTS.get("Sweep")(src, start="0", stop="6000", steps=2, frames=1)
    p.company = True
    src.seq, src.playing = 1, False
    ctrl = Controller.__new__(Controller)
    ctrl._source, ctrl.playing, ctrl.latest = src, False, {}
    ctrl._plots = type("Set", (), {"update": lambda self, on_error: {"p1": p.update()}, "plots": {"p1": p}})()
    ctrl._model = type("M", (), {"sink": type("S", (), {"overload": lambda self: "clipping"})()})()
    ctrl.report_error = None
    shown = ctrl.render()["p1"]
    assert [k for k, _ in shown.readout].count("Input") == 1
    assert "Input" not in dict(p._shown.readout) # the frame the plot keeps is as it made it

def test_network_does_not_transmit_again_to_redraw_a_stopped_block_and_keeps_a_standard_once():
    state = {"g": -1.0}
    p, src = _network(lambda f: state["g"] * np.exp(-2j * np.pi * f * 1e-6), mode="S11 reflection")
    src.seq = 1
    p.set("standard", "short")
    p.update()
    short = p._cal["short"].copy()
    state["g"] = 0.3 # the device is connected before Measure is chosen: the short stays what it was
    src.seq = 2
    p.update()
    np.testing.assert_array_equal(p._cal["short"], short)
    src.playing, sent = False, src.model.sink.sent
    p.set("standard", "open")
    assert "step, play or Capture" in dict(p.update().readout)["Standard"] and src.model.sink.sent == sent and "open" not in p._cal

def test_the_counting_plots_count_a_block_once_however_often_it_is_drawn():
    model = FakeModel(fs=1e6, nfft=1024)
    src = Source(model)
    occupancy, meter, counter = PLOTS.get("Channel Occupancy")(src), PLOTS.get("Power Meter")(src, unit="dBFS"), PLOTS.get("Frequency Counter")(src)
    model.samples = _tone_block(123456.0, noise=0.01)
    src.tick()
    first = dict(occupancy.update().readout)["Frames"]
    for p in (meter, counter):
        p.update()
    for _ in range(3):
        assert dict(occupancy.update().readout)["Frames"] == first
        meter.update()
        counter.update()
    assert len(meter.readings) == len(counter.readings) == 1

def test_an_edge_that_has_to_last_fires_once_it_has():
    from pyspecan.measure.trigger import held_edges
    level = np.array([0, 0, 5, 5, 5, 5, 0, 5, 0, 5, 5])
    hit, crossed, over, run = held_edges(level, 1, need=3, slope="rising")
    assert np.flatnonzero(hit).tolist() == [4] and crossed == 3 and over and run == 2
    more, *_ = held_edges(np.array([5, 5]), 1, need=3, slope="rising", last=over, run=run)
    assert np.flatnonzero(more).tolist() == [0]

def test_a_locked_in_phase_holds_from_block_to_block():
    model = FakeModel(fs=1e6, nfft=1024)
    model.sink = type("Sink", (), {"block_index": 0})()
    src = Source(model)
    p = PLOTS.get("Lock-in")(src, ref="123457", tc="2m")
    phases = []
    n = 20000
    for i in range(3):
        model.sink.block_index = i * n
        model.samples = np.exp(2j * np.pi * 123457 * (np.arange(n) + i * n) / 1e6).astype(np.complex64)
        src.tick()
        phases.append(float(dict(p.update().readout)["Phase"].split()[0]))
    assert phases == pytest.approx([0.0] * 3, abs=0.05)

def test_dragging_one_of_a_plots_own_boxes_moves_only_it():
    boxes = [Band(lo=lo, hi=lo + 10.0, edit=("lo", "hi"), owner="") for lo in (0.0, 100.0, 200.0)]
    axis = Axis(bands=boxes)
    drag = Drag(0, "move", 100.0, 110.0, edit=("lo", "hi"), start=105.0)
    drag.to(135.0, 30.0)
    assert [(b.lo, b.hi) for b in preview(axis, drag, 0).bands] == [(0.0, 10.0), (130.0, 140.0), (200.0, 210.0)]

def test_a_sweep_on_the_other_channel_reports_that_channels_calibration():
    model = FakeModel(fs=1000.0, nfft=64)
    src = Source(model)
    shown = {"offset": -10.0, "accuracy": 0.5, "max_input_dbm": 0.0}
    src.level_calibration = lambda: shown # type: ignore
    src.sweep_channel = lambda: 1         # type: ignore
    p = PLOTS.get("Sweep")(src, start="0", stop="6000", unit="dBm")
    p._cals = {0.0: {"offset": -20.0, "accuracy": 1.0, "max_input_dbm": -15.0}, 1.0: {"offset": -21.0, "accuracy": 3.0, "max_input_dbm": -5.0}}
    assert p.cal_readout() == [("Cal", "radio, ±3 dB")]
    assert p.readout_calibration()["max_input_dbm"] == -15.0
    p._cals[2.0] = None # a step without one took the manual Cal
    assert p.cal_readout()[0] == ("Cal", "manual")
    p.set("aside", "streaming channel")
    assert p.readout_calibration() is shown
