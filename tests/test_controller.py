"""Controller core, model block sizing and the console renderer, against a real file sink"""
import importlib.util
import json

import numpy as np
import pytest

from pyspecan.config import Sink
from pyspecan.controller.base import Controller
from pyspecan.model.model import GetModel
from pyspecan.plots.frame import Axis, Frame, Image, Trace
from pyspecan.view.CUI.draw import draw_frame

FS = 10_000

@pytest.fixture
def capture(tmp_path):
    """A cf32 capture of two tones, 1 second"""
    t = np.arange(FS) / FS
    sig = (np.exp(2j*np.pi*1000*t) + 0.5*np.exp(-2j*np.pi*2500*t)).astype(np.complex64) # what pysdrlib calls cf32
    path = tmp_path / "capture.cf32"
    sig.tofile(path)
    return path

class Recorder(Controller):
    """A controller that keeps what it was asked to show"""
    def __init__(self, model, **kwargs):
        super().__init__(model, None, **kwargs)
        self.ticks = []
    def deliver(self, frames, status):
        self.ticks.append((frames, status))

def make(capture, **kwargs):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256, **kwargs)
    return Recorder(GetModel(Sink.FILE)(**kw), **kw)

# --- model --- #
def test_block_size_follows_sweep_time_within_limits(capture):
    m = make(capture).model
    assert m.get_block_size() == 500          # 50 ms of 10 kHz
    m.set_sweep_time(1)                       # asks for 10 samples: at least min_fft frames
    hop = int(256 * (1 - m.get_overlap()))
    assert m.get_block_size() == 256 + 2*hop
    m.set_sweep_time(10_000)                  # asks for the whole file: at most max_fft frames / block_max
    assert m.get_block_size() == min(256 + 511*hop, 1024*1024)
    assert m.get_sweep_time() == pytest.approx(m.get_block_size() / FS * 1000)

def test_changing_settings_does_not_rewind_the_file(capture):
    c = make(capture)
    c.command("next")
    pos = c.sink.cur_samp
    assert pos > 0
    c.setting("nfft_exp", 9)
    c.setting("overlap", 0.5)
    c.setting("sweep", 80)
    assert c.sink.cur_samp == pos

def test_model_validation(capture):
    m = make(capture).model
    with pytest.raises(ValueError):
        m.set_overlap(1.0)
    for bad in (2, 1000, 0, 2**21):
        with pytest.raises(ValueError):
            m.set_nfft(bad) # a power of two from 4 to 2**20, so the exponent shown restores the size
    m.set_nfft(2048)
    assert m.get_nfft() == 2048

# --- playback --- #
def test_spectrogram_adds_one_row_per_refresh(capture):
    """Each refresh adds exactly one spectrogram row, however many frames the block holds"""
    c = make(capture)
    c.setting("nfft_exp", 8)
    swept = c.add_plot("Spectrogram")
    c.set_plot(swept, "max_count", 4096)
    c.add_plot("Persistence")                      # realtime psd, runs on the same block
    c.plots.get(swept).set("vbw", 0)
    ticks = 0
    while c.step():
        im = c.ticks[-1][0][swept].axes[0].image
        assert im.data.shape[0] == 1 or (im.clear and im.data.shape[0] == ticks + 1) # or the history recolored (new levels)
        ticks += 1
    assert ticks > 0
    assert c.message == "" and c.step() is False   # then the end of the file

def test_commands_and_errors(capture):
    c = make(capture)
    with pytest.raises(ValueError):
        c.command("bogus")
    with pytest.raises(ValueError):
        c.setting("nfft_exp", 99)
    with pytest.raises(ValueError):
        c.setting("fs", "not a rate")
    with pytest.raises(ValueError):
        c.setting("path", "/nonexistent")
    c.command("start")
    assert c.playing
    c.command("stop")
    c.command("next"); c.command("next")
    block = c.model.get_block_size()
    assert c.sink.cur_samp == 2 * block
    c.command("prev")
    assert c.sink.cur_samp == block
    c.command("reset")
    assert c.sink.cur_samp == 0

def test_prev_does_not_stitch_carried_samples(capture):
    c = make(capture)
    c.add_plot("Persistence")
    c.step(); c.step()
    assert c.step(forward=False)  # jumps back, the stream starts over instead of joining unrelated samples
    assert all(not s.carry.size or s.seen == c.source.seq for s in c.source._streams.values())

def test_tick_paces_and_stops_at_the_end(capture):
    c = make(capture, show=0)
    c.setting("show", 0)
    c.command("start")
    n = 0
    while c.tick():
        n += 1
    assert n == FS // c.model.get_block_size()
    assert not c.playing and c.message == "END"

def test_plot_types_follow_the_views_features(capture):
    c = make(capture)
    c.FEATURES = {"line"}
    from pyspecan.plots import PLOTS
    # the registry's own order (the picker's), minus what a line-only view cannot draw and what needs a radio
    assert c.plot_types == [n for n, cls in PLOTS.items() if cls.FEATURES <= {"line"} and not cls.NEEDS_RADIO]
    assert c.plot_types[:3] == ["PSD", "FFT", "IQ"] and "Sweep" not in c.plot_types and "Spectrogram" not in c.plot_types
    with pytest.raises(ValueError):
        c.add_plot("Spectrogram")

def test_state_is_json_serializable(capture):
    import json
    c = make(capture)
    c.add_plot("PSD")
    json.dumps(c.get_state())

# --- console renderer --- #
def _frames():
    x = np.linspace(-1, 1, 500)
    yield Frame([Axis(xmin=-5e3, xmax=5e3, xfmt="freq", ymin=-100, ymax=0, traces=[Trace(np.sin(x*9)*50-50)])], "line")
    yield Frame([Axis(traces=[Trace(np.sin(x*30), x)])], "xy autorange")
    yield Frame([Axis(xmin=-1, xmax=1, ymin=-1, ymax=1, square=True, traces=[Trace(x, x, kind="scatter")])], "scatter")
    yield Frame([Axis(xmin=0, xmax=1, image=Image(np.arange(5000, dtype=np.uint8).reshape(50, 100), "magma"))], "image")
    yield Frame([Axis(xmin=0, xmax=1, ymin=-100, ymax=0, offscale="above", image=Image(np.zeros((8, 8), np.uint8), "hot")),
                 Axis(traces=[Trace(np.full(3, np.nan))])], "two axes")

@pytest.mark.parametrize("color", [True, False])
@pytest.mark.parametrize("size", [(100, 30), (20, 6), (200, 12)])
def test_draw_frame_fits_its_box(color, size):
    import re
    width, height = size
    for frame in _frames():
        images = [ax.image.data if ax.image else None for ax in frame.axes]
        lines = draw_frame(frame, images, width, height, color)
        assert lines and len(lines) <= height + len(frame.axes)
        for line in lines:
            visible = re.sub(r"\x1b\[[0-9;]*m", "", line)
            assert len(visible) <= width, (frame.title, len(visible), width)

# --- opening files after launch (the browser / file dialog flow) ---
def test_file_chosen_after_launch_plays(capture, tmp_path):
    kw = dict(fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)       # started without -f
    with pytest.raises(ValueError):
        c.command("start")                               # nothing to play yet
    c.setting("path", str(capture))
    c.add_plot("PSD")
    c.command("next")
    assert c.ticks and c.sink.cur_samp == c.model.get_block_size()

    other = tmp_path / "other.cf32"                      # switching files reopens
    np.zeros(2000, np.complex64).tofile(other)
    c.setting("path", str(other))
    assert c.sink.cur_samp == 0 and c.sink.max_samp == 2000
    c.command("next")
    assert c.sink.cur_samp == c.model.get_block_size()

def test_playback_failures_say_why(capture, capsys):
    c = make(capture)
    c.sink.dev.read = lambda count: (_ for _ in ()).throw(RuntimeError("disk on fire"))
    c.command("start")
    assert c.tick() is False
    assert "disk on fire" in c.message and "disk on fire" in capsys.readouterr().err

def test_draw_frame_shows_markers_bands_and_readout():
    import re

    from pyspecan.plots.frame import Band, Marker
    x = np.linspace(-1, 1, 400)
    ax = Axis(xmin=-5e3, xmax=5e3, xfmt="freq", ymin=-100, ymax=0, traces=[Trace(np.sin(x*9)*50-50)],
              markers=[Marker(1e3, -20.0, "M1"), Marker(-2e3, kind="vline")], bands=[Band(2e3, 3e3, label="ch")])
    from pyspecan.plots.frame import Table, TableRow
    table = Table(["", "Type", "Freq", "Result"], [TableRow("M1", ["M1", "peak", "1 kHz", "-20 dBFS"]), TableRow("", ["", "", "x", "-30 dBFS/Hz"])])
    frame = Frame([ax], "t", readout=[("RBW", "1.7 kHz")], table=table)
    lines = ["".join(re.sub(r"\x1b\[[0-9;]*m", "", l)) for l in draw_frame(frame, [None], 80, 24, True)]
    text = "\n".join(lines)
    assert "▼M1" in text and "ch" in text and "RBW: 1.7 kHz" in text and "M1  peak  1 kHz  -20 dBFS" in text and "-30 dBFS/Hz" in text
    assert len(lines) <= 24 + 1 and all(len(l) <= 80 for l in lines)
    ccdf = Frame([Axis(ymin=-6, ymax=0, yfmt="log10", traces=[Trace(np.linspace(-6, 0, 20))])])
    assert "1e-3" in "\n".join(draw_frame(ccdf, [None], 60, 20, False))

def test_draw_frame_shows_marks_on_images():
    import re

    from pyspecan.plots.frame import Band, Image, Marker
    data = np.full((20, 100), 128, dtype=np.uint8)
    spg = Axis(xmin=-5e3, xmax=5e3, xfmt="freq", image=Image(data),
               markers=[Marker(-3e3, kind="vline", label="M2")], bands=[Band(1e3, 3e3, label="ch")])
    for color in (False, True):
        lines = [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in draw_frame(Frame([spg]), [data], 60, 12, color)]
        body = lines[:-1]
        assert all(l.count("│") >= 4 for l in body[1:-1]) # the axis bar, two band edges and the marker
        assert "M2" in body[0] and "ch" in body[-1]
        assert all(len(l) <= 60 for l in lines)
    pst = Axis(xmin=-5e3, xmax=5e3, xfmt="freq", ymin=-100, ymax=0, image=Image(data), markers=[Marker(0.0, -50.0, "M1")])
    text = "\n".join(draw_frame(Frame([pst]), [data], 60, 12, False))
    assert "▼M1" in text

def test_draw_frame_shows_level_lines_boxes_and_time():
    import re

    from pyspecan.plots.frame import Band, Image, Marker
    strip = lambda ls: [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in ls]
    ax = Axis(xmin=-1e-3, xmax=1e-3, xfmt="time", ymin=-1, ymax=1, traces=[Trace(np.zeros(50))],
              markers=[Marker(0.0, 0.5, "T", kind="hline")], bands=[Band(-5e-4, 5e-4, ylo=-0.5, yhi=0.0)])
    lines = strip(draw_frame(Frame([ax]), [None], 60, 20, True))
    assert "ms" in lines[-1] and "-1 ms" in lines[-1] # ticks in the unit of the span
    assert any(l.rstrip().endswith("T") for l in lines) # the level's label at the right edge
    data = np.full((20, 100), 128, dtype=np.uint8)
    pst = Axis(xmin=-5e3, xmax=5e3, xfmt="freq", ymin=-100, ymax=0, image=Image(data),
               markers=[Marker(0.0, -50.0, "thr", kind="hline")], bands=[Band(-2e3, 2e3, ylo=-80.0, yhi=-20.0)])
    text = "\n".join(strip(draw_frame(Frame([pst]), [data], 60, 14, False)))
    assert "╌" in text and "thr" in text and "─" in text # level line, its label, the box's top / bottom
    spg = Axis(xmin=-5e3, xmax=5e3, xfmt="freq", image=Image(data), markers=[Marker(0.0, -50.0, "thr", kind="hline")])
    assert "thr" not in "\n".join(draw_frame(Frame([spg]), [data], 60, 14, False)) # no levels to draw it at

def test_trace_points_are_one_per_bin():
    from pyspecan.view.CUI.draw import _trace_x
    ax = Axis(xmin=0.0, xmax=100.0)
    np.testing.assert_allclose(_trace_x(Trace(np.zeros(4)), ax), [0, 25, 50, 75]) # as markers place bins, as tk draws them
    np.testing.assert_allclose(_trace_x(Trace(np.zeros(3)), Axis()), [0, 1, 2])

# --- markers edited by the mouse --- #
def test_marker_edits_redraw_the_current_block_while_stopped(capture):
    c = make(capture)
    pid = c.add_plot("PSD")
    c.command("next")
    n = len(c.ticks)
    mid = c.add_marker(pid, "channel", freq="1000", bw="500")
    assert len(c.ticks) == n + 1 and c.ticks[-1][0][pid].axes[0].bands[0].edit == ("freq", "bw")
    c.set_marker_params(pid, mid, {"freq": "2500.0", "bw": "800.0"})
    band = c.ticks[-1][0][pid].axes[0].bands[0]
    assert (band.lo, band.hi, band.owner) == (2100.0, 2900.0, mid)
    c.del_marker(pid, mid)
    assert len(c.ticks) == n + 3 and c.ticks[-1][0][pid].table is None
    c.playing = True # while playing the next block shows it
    pt = c.add_marker(pid, "point")
    c.set_marker(pid, pt, "freq", "1000")
    assert len(c.ticks) == n + 3
    with pytest.raises(ValueError):
        c.set_marker_params(pid, "M1", {"freq": "1k", "nope": 1}) # nothing applied

def test_marker_set_many_is_all_or_nothing():
    from conftest import FakeModel
    from pyspecan.plots import PLOTS, Source
    psd = PLOTS.get("PSD")(Source(FakeModel()))
    mid = psd.markers.add("channel", freq="100", bw="50")
    psd.markers.set_many(mid, {"freq": "200.5", "bw": "10"})
    assert psd.markers.items[mid]["params"] == {"freq": "200.5", "bw": "10", "preset": "", "filter": "", "rolloff": 0.22}
    for bad in ({"freq": "300", "bw": "abc"}, {"freq": "300", "nope": "1"}):
        with pytest.raises(ValueError):
            psd.markers.set_many(mid, bad)
        assert psd.markers.items[mid]["params"] == {"freq": "200.5", "bw": "10", "preset": "", "filter": "", "rolloff": 0.22}

def test_frames_say_which_markers_the_mouse_can_edit():
    import json

    from tests.test_plots import _two_tones, feed

    from conftest import FakeModel
    from pyspecan.plots import PLOTS, Source
    model = FakeModel(nfft=256)
    src = Source(model)
    for name in ("PSD", "Spectrogram"):
        plot = PLOTS.get(name)(src, vbw=0)
        for kind, params in (("point", {"freq": "100"}), ("peak", {}), ("channel", {"freq": "100", "bw": "50"}), ("obw", {"freq": "100", "span": "200"})):
            plot.markers.add(kind, **params)
        feed(src, model, _two_tones(2048))
        d = json.loads(json.dumps(plot.update().to_dict()))["axes"][0]
        by_owner = {m["owner"]: m for m in d["markers"] if m["owner"]}
        assert set(by_owner) == {"M1", "M2"} and by_owner["M1"]["edit"] == by_owner["M2"]["edit"] == "freq", name # point and (static) peak, the others are bands
        edits = {b["owner"]: b["edit"] for b in d["bands"] if b["edit"]}
        assert edits == {"M3": ["freq", "bw"], "M4": ["freq", "span"]}, name

def test_sample_rate_must_be_positive(capture):
    c = make(capture)
    for bad in ("0", "-1k", "0.0", "nan", "inf"):
        with pytest.raises(ValueError):
            c.setting("fs", bad)
        assert c.sink.get_fs() == FS and c.get_state()["fs"] # the rate and the state sent to a connecting client are untouched
    c.setting("fs", "20k")
    assert c.sink.get_fs() == 20_000
    with pytest.raises(ValueError):
        GetModel(Sink.FILE)(path=str(capture), fmt="cf32", Fs="0") # and a bad launch value fails up front instead of at the first client

def test_plot_settings_redraw_the_current_block_while_stopped(capture):
    c = make(capture)
    pid = c.add_plot("PSD")
    c.command("next")
    n = len(c.ticks)
    c.set_plot(pid, "unit", "dBFS")
    assert len(c.ticks) == n + 1 # the plot shows the new unit without waiting for another block
    c.set_plot(pid, "enabled", False)
    assert len(c.ticks) == n + 1
    c.playing = True
    c.set_plot(pid, "ref_level", "-10")
    assert len(c.ticks) == n + 1 # playing: the next block shows it

def test_a_client_gone_mid_send_is_dropped_quietly():
    import asyncio
    import logging
    pytest.importorskip("fastapi")
    from pyspecan.controller.WEB.websocket import WebSocketManager
    class Gone:
        async def accept(self): pass
        async def send_json(self, msg): raise RuntimeError("Cannot call send once a close message has been sent")
    class Parent:
        log = logging.getLogger("test")
    ws = WebSocketManager(Parent())
    async def run():
        cid = await ws.connect(Gone())
        assert await ws.send(cid, {"type": "state"}) is False and cid not in ws.clients
        assert await ws.send(cid, {"type": "error"}) is False # already dropped: no KeyError
    asyncio.run(run())

def test_draw_frame_log_x_axis():
    import re
    ax = Axis(xmin=10.0, xmax=1e5, xlog=True, xfmt="freq", ymin=-100, ymax=0,
              traces=[Trace(np.linspace(-20, -80, 50), np.geomspace(10, 1e5, 50))])
    lines = [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in draw_frame(Frame([ax]), [None], 60, 12, False)]
    assert lines[-1].split()[0] == "10" and lines[-1].split()[-1] == "100k" and "1k" in lines[-1] # 10 .. 1k .. 100k evenly

def test_marker_actions_through_the_controller_and_console(capture):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder): # the console's marker command on a recording controller
        cmd_marker = Console.cmd_marker
        _need = Console._need
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    mid = c.add_marker(pid, "peak")
    with pytest.raises(ValueError, match="no trace yet"):
        c.marker_action(pid, mid, "next")
    c.command("next")
    before = c.plots.get(pid).markers.items[mid]["params"]["freq"]
    c.cmd_marker([pid, "act", mid, "next"]) # the console's "marker <id> act <marker> next"
    assert c.plots.get(pid).markers.items[mid]["params"]["freq"] != before
    with pytest.raises(ValueError, match="no action"):
        c.marker_action(pid, mid, "sideways")

def test_plot_actions_through_the_controller_and_console(capture):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_act = Console.cmd_act
        _need = Console._need
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    assert c.get_state()["plots"][pid]["actions"] == ["store ref", "clear ref", "store noise", "clear noise", "store flat", "clear flat"]
    c.command("next")
    c.cmd_act([pid, "store", "ref"]) # the console's "act p1 store ref"
    assert c.plots.get(pid).ref is not None
    with pytest.raises(ValueError, match="no action"):
        c.plot_action(pid, "sideways")

def test_trigger_recording_through_the_console(capture, tmp_path, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_trigrec = Console.cmd_trigrec
        _need = Console._need
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    c.cmd_trigrec([str(tmp_path / "events"), "100ms", "1s"]) # the console's "trigrec <dir> <before> <after>"
    assert c.trigrec is not None and c.trigrec.pre == 0.1
    c.cmd_trigrec(["off"])
    assert c.trigrec is None and "off" in capsys.readouterr().out


def test_state_groups_the_plot_types(capture):
    c = make(capture)
    s = c.get_state()
    assert set(s["plot_info"]) == set(s["plot_types"]) and s["categories"][0] == "Spectrum"
    groups = c.plot_groups()
    assert [n for _, names in groups for n in names] == [n for cat, _ in groups for n in s["plot_types"]
                                                         if s["plot_info"][n]["category"] == cat] # by category, in order
    assert sorted(n for _, names in groups for n in names) == sorted(s["plot_types"]) # each once

def test_export_through_the_controller_and_console(capture, tmp_path):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_export = Console.cmd_export
        _need = Console._need
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    with pytest.raises(ValueError, match="drawn nothing yet"):
        c.export(pid, "csv")
    c.command("next")
    assert c.export(pid, "csv").startswith("axis,label,trace,x,y")
    with pytest.raises(ValueError, match="no table"):
        c.export(pid, "table") # no markers
    with pytest.raises(ValueError, match="one of"):
        c.export(pid, "xls")
    out = tmp_path / "psd.json"
    c.cmd_export([pid, "json", str(out)]) # the console's "export p1 json psd.json"
    assert json.loads(out.read_text())["axes"]
    c.del_plot(pid)
    c.add_plot("Scope")
    c.command("next")
    assert pid not in c.latest # a removed plot's frame is let go

def test_showing_a_tab_draws_it_while_stopped(capture):
    c = make(capture)
    first = c.plots.visible()[0]
    c.command("next")
    t = c.add_tab("Time")                       # a new tab is shown, empty
    assert c.plots.active == t and c.plots.visible() == []
    scope = c.add_plot("Scope")
    c.show_tab(0)
    assert set(c.ticks[-1][0]) == {first}       # only the shown tab's plots
    c.move_plot(first, None, "tab", t)          # moved into the hidden tab: nothing left to draw here
    c.show_tab(t)
    assert set(c.ticks[-1][0]) == {scope, first}
    c.resize_split(t, [], [2, 1])
    assert c.plots.tabs[t].root.sizes == pytest.approx([2 / 3, 1 / 3])
    assert json.loads(c.save_layout())["active"] == t
    c.del_tab(t)
    assert [x.name for x in c.plots.tabs] == ["Main"] and not c.plots.plots

def test_console_tab_and_layout_commands(capture, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder): # the console's commands on a recording controller
        cmd_tab = Console.cmd_tab
        cmd_move = Console.cmd_move
        cmd_layout = Console.cmd_layout
        _tab_index = Console._tab_index
        _tree_lines = Console._tree_lines
        cmd_plots = Console.cmd_plots
        _print_plot = Console._print_plot
        _need = Console._need
        frames: dict = {}
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256, layout_items=["PSD", "FFT", None, "IQ"])
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    c.cmd_layout([])
    out = capsys.readouterr().out
    assert "* 1 Main  (3 plots)" in out and "stacked" in out and "side by side  (50%)" in out and "p3 IQ  (50%)" in out
    c.cmd_tab(["new", "Spare", "tab"])
    assert [t.name for t in c.plots.tabs] == ["Main", "Spare tab"] and c.plots.active == 1
    c.cmd_move(["p1", "tab", "Spare tab"])
    assert c.plots.visible() == ["p1"]
    c.cmd_tab(["1"])
    assert c.plots.active == 0 and c.plots.visible() == ["p2", "p3"]
    capsys.readouterr()
    c.cmd_plots([])
    out = capsys.readouterr().out
    assert "tab 1 Main (shown)" in out and "tab 2 Spare tab (hidden, its plots don't run: `tab 2` shows it)" in out
    assert out.index("tab 2") < out.index("p1   PSD")    # each plot under its tab
    c.cmd_tab(["rename", "2", "Spectrum"])
    assert c.plots.tabs[1].name == "Spectrum"
    with pytest.raises(ValueError, match="no tab 'x'"):
        c.cmd_tab(["x"])
    c.cmd_tab(["del", "Spectrum"])
    assert [t.name for t in c.plots.tabs] == ["Main"] and "p1" not in c.plots.plots

def test_a_rate_equal_to_the_default_still_counts_as_given(capture):
    """Whether Fs / cf were asked for is known from them being given, not from differing from the defaults"""
    kw = dict(path=str(capture), fmt="cf32", nfft=256)
    sink = GetModel(Sink.FILE)(Fs="1", cf="0", **kw).sink
    assert sink.asked == {"Fs": True, "cf": True} and sink.given == {"Fs": False, "cf": False} # a file opened later brings its own
    assert GetModel(Sink.FILE)(**kw).sink.asked == {"Fs": False, "cf": False}
    sink = GetModel(Sink.FILE)(Fs="1", **kw).sink
    sink.set_cf(5)
    assert sink.asked == {"Fs": True, "cf": True} # setting one later is asking for it


def test_the_terminal_line_says_what_is_playing(capture):
    import io
    c = make(capture)
    out = io.StringIO()
    c.start_console(show=True, stream=out) # (a terminal draws it in place, a file gets a line now and then)
    c.console._status.every = 0
    c.playing = True
    for _ in range(3):
        c.step()
    c.stop_console()
    text = out.getvalue()
    assert c.console is None
    assert "playing" in text and "10 kHz @ 0 Hz" in text and "000:00:" in text, text # the state, the tuning, the position
    c.start_console(show=False, stream=out)
    before = out.getvalue()
    c.step()
    c.stop_console()
    assert out.getvalue() == before # show=False draws nothing

def test_the_terminal_line_is_for_the_event_driven_views_and_can_be_turned_off(capture):
    from pyspecan.controller.CUI.base import Controller as CUI
    from pyspecan.controller.WEB.base import Controller as WEB
    assert WEB.CONSOLE_STATUS and not CUI.CONSOLE_STATUS and not Controller.CONSOLE_STATUS
    assert make(capture, no_status=True).no_status and not make(capture).no_status

def test_a_plot_error_clears_when_the_next_block_renders(capture):
    c = make(capture, show=0)
    c.setting("show", 0)
    c.command("start")
    c.message = "ERROR: ValueError: one bad block"
    assert c.tick()
    assert c.message == ""

def test_the_last_block_is_what_is_left(capture):
    c = make(capture)
    c.setting("sweep", 400) # 4000 samples a block: the third has 2000
    assert FS % c.model.get_block_size()
    while c.step():
        pass
    assert c.sink.cur_samp == FS # the short tail was played, not dropped

def test_spectrogram_image_survives_nan_and_zero_bins():
    from pyspecan.plots.reduce import db_image
    db = np.full((4, 8), -60.0); db[1, 2] = np.nan; db[2, 3] = -np.inf
    im = db_image(db)
    assert im.dtype == np.uint8 and im.shape == (4, 8) and im.max() >= 254 and im[1, 2] > 250 and im[1, 2] == im[0, 0]

def test_export_limits_is_the_log_of_the_limit_verdicts(capture):
    class Both(Recorder):
        pass
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.command("next")
    with pytest.raises(ValueError, match="tested no limit"):
        c.export(pid, "limits")
    c.plots.get(pid).markers.add("limit", level=-300.0) # nothing is under it: the first block fails
    c.command("next")
    lines = c.export(pid, "limits").splitlines()
    assert lines[0] == "time,marker,verdict,margin_db,freq_hz" and lines[1].split(",")[1:3] == ["M1", "FAIL"]

def test_state_recalls_the_layout_model_and_traces(capture):
    import json

    import numpy as np
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.set_plot(pid, "t2_mode", "max hold")
    c.set_plot(pid, "vbw", "0")
    c.command("next")
    c.command("next")
    held = np.array(c.plots.get(pid)._traces[1].data)
    c.plots.get(pid).act("store ref")
    text = c.save_state()
    d = json.loads(text)
    assert d["format"] == "pyspecan-state" and d["model"]["nfft_exp"] == 8 and d["plots"][0]["traces"]["2"]["n"] == 256
    assert "ref" in d["plots"][0] and "1" in d["plots"][0]["traces"]
    c.setting("nfft_exp", 9)
    c.setting("overlap", 0.25)
    c.load_layout('{"tabs": [{"name": "Main", "layout": {"type": "Scope"}}]}') # another layout altogether
    c.load_state(text)
    assert c.model.get_nfft() == 256 and c.model.get_overlap() == pytest.approx(d["model"]["overlap"])
    back = c.plots.get(c.plots.visible()[0])
    assert back.NAME == "PSD" and back.mode(1) == "max hold"
    assert np.allclose(back._traces[1].data, held, atol=1e-3) # a held trace comes back (float32)
    assert back.ref is not None and back.ref[2] == back.unit
    for bad, match in (("{}", "not a pyspecan state"), ('{"format": "pyspecan-state", "version": 9}', "version"),
                       ("nope", "not valid json")):
        with pytest.raises(ValueError, match=match):
            c.load_state(bad)
    broken = json.loads(text)
    broken["plots"][0]["traces"]["2"]["y"] = "!!"
    with pytest.raises(ValueError, match="base64"):
        c.load_state(json.dumps(broken))
    assert c.plots.get(c.plots.visible()[0]) is back # nothing changed by the failed recall


def test_report_is_a_page_with_the_drawing_readout_table_and_limit_log(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    with pytest.raises(ValueError, match="nothing has been drawn"):
        c.report()
    pid = c.plots.visible()[0]
    c.plots.get(pid).markers.add("peak")
    c.plots.get(pid).markers.add("limit", level=-300.0)
    c.command("next")
    page = c.report("Bench & test <1>")
    assert page.startswith("<!DOCTYPE html>") and "<title>Bench &amp; test &lt;1&gt;</title>" in page
    assert "<polyline" in page and "RBW" in page and "Sample rate" in page and "10 kHz" in page
    assert "Limit verdicts" in page and 'class="fail"' in page # the FAIL is marked
    assert "<script" not in page and "http://" not in page.replace("http://www.w3.org/2000/svg", "")

def test_report_draws_images_and_leaves_out_what_a_page_cannot_show():
    from pyspecan.plots import report
    from pyspecan.plots.frame import Band, Marker
    img = np.arange(64, dtype=np.uint8).reshape(8, 8) * 4
    ax = Axis(xmin=0, xmax=1, ymin=0, ymax=1, image=Image(img, cmap="hot"), xfmt="time", markers=[Marker(0.5, 0.5, "<m>")],
              bands=[Band(0.1, 0.2, "#ff0000")])
    svg = report.axis_svg(ax)
    assert "data:image/png;base64," in svg and "&lt;m&gt;" in svg and "<rect" in svg
    assert "not drawn" in report.axis_svg(Axis(projection="3d"))
    assert "not drawn" in report.axis_svg(Axis(image=Image(img, scroll=True, rows=8)))
    raw = report.png(np.zeros((3, 2, 3), np.uint8))
    assert raw[:8] == b"\x89PNG\r\n\x1a\n" and raw.endswith(b"IEND\xaeB`\x82")
    # a log axis, a log y and nan points must not break the drawing
    ax = Axis(xmin=10, xmax=1e5, ymin=-9, ymax=-3, xlog=True, yfmt="log10", traces=[Trace(np.array([-5.0, np.nan, -7.0]), np.array([10.0, 100.0, 1e4]))])
    assert "<polyline" in report.axis_svg(ax) and "1e-6" in report.axis_svg(ax)


def test_calibrate_reads_the_strongest_peak_as_a_known_power(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.command("next")
    with pytest.raises(ValueError, match="power unit"):
        c.calibrate(pid, -30.0) # dB/Hz: no power to read
    c.set_plot(pid, "unit", "dBm")
    c.set_plot(pid, "window", "rect")
    c.command("next")
    msg = c.calibrate(pid, -30.0)
    assert "set to -30.00 dBm" in msg and c.plots.globals["cal_source"] == "manual"
    c.command("next")
    assert float(np.max(c.plots.get(pid).last)) == pytest.approx(-30.0, abs=1.0) # the 0 dBFS tone now reads -30 dBm
    c.set_plot(pid, "unit", "dBuV")
    c.command("next")
    assert float(np.max(c.plots.get(pid).last)) == pytest.approx(-30.0 + 90 + 10 * np.log10(50), abs=1.0) # the same level in dBuV
    with pytest.raises(ValueError):
        c.calibrate("p99", -30.0)

def test_transducer_table_adds_to_every_calibrated_unit(capture, tmp_path):
    t = tmp_path / "cable.csv"
    t.write_text("-5k, 3\n5k, 3\n") # a 3 dB cable
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.set_plot(pid, "unit", "dBm")
    c.set_plot(pid, "window", "rect")
    c.command("next")
    plain = float(np.max(c.plots.get(pid).last))
    c.setting("transducer", str(t))
    c.command("next")
    assert float(np.max(c.plots.get(pid).last)) == pytest.approx(plain + 3.0, abs=0.2)
    assert "Transducer" in dict(c.latest[pid].readout)
    c.set_plot(pid, "unit", "dBFS") # an uncalibrated unit has nothing to add the cable to
    c.command("next")
    assert float(np.max(c.plots.get(pid).last)) == pytest.approx(plain, abs=0.2)
    with pytest.raises(ValueError):
        c.setting("transducer", str(tmp_path / "missing.csv"))


def test_record_on_trigger_writes_the_samples_around_each_event(capture, tmp_path):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    out = tmp_path / "caps"
    assert "recording on trigger" in c.trigger_record(str(out), pre=0.06, post=0.05) # 600 samples before, 500 after
    for _ in range(3):
        c.command("next") # 500-sample blocks, no event: nothing is written
    assert not list(out.glob("*")) and c.trigrec.files == []
    c.command("trigger") # the event rides on the next block
    assert len(c.trigrec.files) == 1 and c.trigrec.out is not None
    c.command("next")
    c.command("next")
    assert c.trigrec.out is None # 500 samples after the trigger, then the file is closed
    data = [p for p in out.glob("*.sigmf-data")]
    meta = [p for p in out.glob("*.sigmf-meta")]
    assert len(data) == 1 and len(meta) == 1
    samples = data[0].stat().st_size // 8 # cf32
    assert 1000 <= samples <= 2500 # the held blocks, the trigger's block and the ones after it
    notes = json.loads(meta[0].read_text())["annotations"]
    assert [n["core:sample_start"] for n in notes if n.get("core:label") == "trigger"] == [1000] # where the block that fired starts
    assert "off" in c.trigger_record("off") and c.trigrec is None
    with pytest.raises(ValueError):
        c.trigger_record(str(out), pre=-1)

def test_record_on_trigger_that_fails_is_reported_and_stops(capture, tmp_path, capsys):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    c.trigger_record(str(tmp_path), pre=1e7) # more samples than it will hold at this rate
    c.step()
    assert c.trigrec is None and c.message.startswith("ERROR")
    assert "trigger recording stopped" in capsys.readouterr().err or "samples to hold" in c.message


def test_console_runs_a_script_and_stops_at_the_first_failure(capture, tmp_path, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_run = Console.cmd_run
        cmd_wait = Console.cmd_wait
        cmd_trigrec = Console.cmd_trigrec
        cmd_calibrate = Console.cmd_calibrate
        cmd_report = Console.cmd_report
        execute = Console.execute
        _need = Console._need
        def __init__(self, model, **kw):
            super().__init__(model, **kw)
            self.commands = {"wait": ("", "", self.cmd_wait), "trigrec": ("", "", self.cmd_trigrec), "report": ("", "", self.cmd_report),
                             "calibrate": ("", "", self.cmd_calibrate), "next": ("", "", lambda a: self.command("next"))}
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    page = tmp_path / "out.html"
    ok = tmp_path / "ok.txt"
    ok.write_text(f"# a measurement\nnext\n\nwait 0   # settle\nreport {page}\n")
    c.cmd_run([str(ok)])
    assert page.read_text().startswith("<!DOCTYPE html>") and "ran 5 lines" in capsys.readouterr().out
    bad = tmp_path / "bad.txt"
    bad.write_text(f"next\ncalibrate {pid} abc\nreport {tmp_path / 'never.html'}\n")
    with pytest.raises(ValueError, match="line 2 failed, stopped there"):
        c.cmd_run([str(bad)])
    assert not (tmp_path / "never.html").exists() # nothing after the failure ran
    assert not c.execute("bogus") and c.execute("   ") and c.execute("# only a comment")
    with pytest.raises(ValueError):
        c.cmd_wait(["abc"])
    with pytest.raises(ValueError):
        c.cmd_wait(["99999"])


def test_marker_to_center_and_to_reference_level():
    kw = dict(device="sim", Fs="1M", cf="100M", nfft=256, arg=["tone=200000"])
    model = GetModel(Sink.LIVE)(**kw)
    c = Recorder(model, **kw)
    pid = c.plots.visible()[0]
    mid = c.add_marker(pid, "peak")
    with pytest.raises(ValueError, match="no position yet"):
        c.marker_action(pid, mid, "to center")
    c.command("next")
    f, level = c.plots.get(pid).markers.positions[mid]
    assert abs(f - 100.2e6) < 10e3 # the radio's tone
    c.marker_action(pid, mid, "to ref")
    assert c.plots.get(pid).ref_level == pytest.approx(round(level, 1), abs=0.05)
    c.marker_action(pid, mid, "to center")
    assert c.model.get_cf() == pytest.approx(f, abs=1.0)
    pt = c.add_marker(pid, "point")
    assert "to center" in [m for m in c.plots.get(pid).markers.describe() if m["id"] == pt][0]["actions"]
    delta = c.add_marker(pid, "delta")
    with pytest.raises(ValueError, match="no action"):
        c.marker_action(pid, delta, "to center") # a delta marker has no position of its own to go to


def test_listen_writes_the_demodulated_signal_to_a_wav_file(capture, tmp_path):
    import wave
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    out = tmp_path / "listen.wav"
    assert "listening to 1000 Hz as USB" in c.listen("usb", 1000.0, 2800.0, str(out)) # the capture's 1 kHz tone: the carrier, in USB
    for _ in range(4):
        c.command("next")
    assert c.listener is not None
    assert c.listen("off") == "listening off" and c.listener is None
    with wave.open(str(out)) as w:
        assert w.getframerate() == 48_000 and w.getnchannels() == 1 and w.getnframes() > 4 * 500 / FS * 48_000 * 0.8
    with pytest.raises(ValueError, match="unknown mode"):
        c.listen("qam")
    if importlib.util.find_spec("sounddevice") is None:
        with pytest.raises(ValueError, match="sounddevice"):
            c.listen("am") # no speakers module in this environment
    # a frequency outside the span stops listening and says so
    c.listen("am", 1e6, None, str(tmp_path / "x.wav"))
    c.step()
    assert c.listener is None and c.message.startswith("ERROR")


def test_a_console_line_keeps_the_backslashes_of_a_windows_path():
    from pyspecan.controller.CUI.base import split_line
    assert split_line(r'report C:\Users\me\out.html "a b" # note', windows=True) == ["report", r"C:\Users\me\out.html", "a b"]
    assert split_line(r"open 'my file.cf32'", windows=True) == ["open", "my file.cf32"]
    assert split_line(r'report a\ b "c d"', windows=False) == ["report", "a b", "c d"]
    with pytest.raises(ValueError):
        split_line('report "unclosed', windows=True)

def test_a_plot_dropped_on_another_lands_beside_it(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    first = c.plots.visible()[0]
    pid = c.add_plot("PSD", target=first, where="right")
    assert pid in c.plots.visible()
    assert c.plots.tab_of(pid) == c.plots.tab_of(first)
    end = c.add_plot("PSD", where="end")
    assert end in c.plots.visible()
    with pytest.raises(ValueError):
        c.add_plot("PSD", target=first, where="sideways")

def test_the_setup_chain_and_the_measurement_line_through_state_and_console(capture, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    from pyspecan.controller.setup import measurement
    class Both(Recorder):
        cmd_setup = Console.cmd_setup
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    names = [b["name"] for b in c.get_state()["setup"]]
    assert names == ["Input", "Front end", "Capture", "Trigger", "Analysis", "Display"], names
    got = [m["name"] for m in measurement(c, pid)]
    assert got[:2] == ["Center", "Span"] and "FFT" in got
    c.cmd_setup([])
    out = capsys.readouterr().out
    assert "measuring" in out and "1. Input" in out and "6. Display" in out

def test_presets_save_recall_delete_and_go_back_to_the_start(capture, tmp_path, monkeypatch):
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    assert c.presets() == [] and c.get_state()["presets"] == []
    c.add_plot("PSD")
    two = len(c.plots.visible())
    assert c.save_preset("two plots") == "two plots"
    assert c.get_state()["presets"] == ["two plots"]
    c.preset_default()
    assert len(c.plots.visible()) == two - 1
    c.recall_preset("two plots")
    assert len(c.plots.visible()) == two
    c.delete_preset("two plots")
    assert c.presets() == []
    for bad in ("../x", "", "a/b"):
        with pytest.raises(ValueError, match="preset name"):
            c.save_preset(bad)
    with pytest.raises(ValueError, match="no preset"):
        c.recall_preset("nope")

def test_the_console_preset_command(capture, tmp_path, monkeypatch, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    class Both(Recorder):
        cmd_preset = Console.cmd_preset
        cmd_plots = lambda self, args: None
        _need = Console._need
        frames: dict = {}
        scrollers: dict = {}
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    c.cmd_preset(["save", "mine"])
    c.cmd_preset([])
    out = capsys.readouterr().out
    assert "saved preset mine" in out and "mine" in out
    c.cmd_preset(["load", "mine"])
    c.cmd_preset(["default"])
    c.cmd_preset(["del", "mine"])
    with pytest.raises(ValueError):
        c.cmd_preset(["bogus"])

def test_a_recording_is_not_tuned_to_what_it_shows(capture):
    c = make(capture)
    c.command("next")
    mid = c.add_marker(c.plots.visible()[0], "peak")
    c.command("next")
    with pytest.raises(ValueError, match="can't be tuned"):
        c.auto_tune()
    with pytest.raises(ValueError, match="can't be tuned"):
        c.marker_action(c.plots.visible()[0], mid, "to center")
    assert c.model.get_cf() == 0

def test_auto_tune_goes_to_the_strongest_signal(capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_autotune = Console.cmd_autotune
    kw = dict(device="sim", Fs="1M", cf="100M", nfft=256, arg=["tone=200000"])
    model = GetModel(Sink.LIVE)(**kw)
    c = Both(model, **kw)
    with pytest.raises(ValueError, match="no spectrum"):
        c.auto_tune()
    c.command("next")
    msg = c.auto_tune()
    assert msg.startswith("Tuned to")
    assert abs(c.model.get_cf() - 100.2e6) < 10e3, c.model.get_cf()
    c.cmd_autotune([])
    assert "Tuned to" in capsys.readouterr().out

def test_every_plot_says_whether_its_limits_pass(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.command("next")
    assert "Limits" not in dict(c.render()[pid].readout)
    mid = c.add_marker(pid, "limit", level=100.0, freq="0", span="5k")
    assert dict(c.render()[pid].readout)["Limits"] == "PASS"
    c.set_marker(pid, mid, "level", -200.0)
    assert dict(c.render()[pid].readout)["Limits"] == "FAIL"

def test_a_preset_is_recalled_at_launch(capture, tmp_path, monkeypatch):
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    c.add_plot("PSD")
    n = len(c.plots.visible())
    c.save_preset("two")
    again = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    again.start_preset("two")
    assert len(again.plots.visible()) == n
    missing = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    missing.start_preset("nope")
    assert "nope" in missing.message

@pytest.mark.parametrize("view", ["web", "tk", "cui"])
def test_a_preset_is_recalled_at_launch_by_every_view(capture, view):
    """Recalling draws and publishes the state: only once the view's controller has set itself up"""
    if view == "web":
        pytest.importorskip("fastapi")
    if view == "tk":
        pytest.importorskip("tkinter")
    from pyspecan.specan import SpecAn
    s = SpecAn(view, "file", path=str(capture), fmt="cf32", Fs=str(FS), nfft=256, preset="Spectrum", run=False)
    try:
        assert not s.controller.message.startswith("preset")
    finally:
        s.controller.quit()

def test_factory_layouts_and_numbered_registers(capture, tmp_path, monkeypatch, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    from pyspecan.controller.presets import FACTORY
    monkeypatch.setenv("PYSPECAN_PRESETS", str(tmp_path / "presets"))
    class Both(Recorder):
        cmd_register = Console.cmd_register
        cmd_preset = Console.cmd_preset
        cmd_plots = lambda self, args: None
        _need = Console._need
        frames: dict = {}
        scrollers: dict = {}
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    assert c.get_state()["factory_presets"] == list(FACTORY) and c.get_state()["registers"] == []
    for name in FACTORY: # each one loads
        c.recall_preset(name)
        assert c.plots.visible()
    c.recall_preset("Spectrum and waterfall")
    assert len(c.plots.visible()) == 2
    with pytest.raises(ValueError, match="factory preset"):
        c.save_preset("Spectrum")
    c.save_register(3)
    assert c.registers() == [3] and c.get_state()["registers"] == [3]
    c.recall_preset("Spectrum")
    assert len(c.plots.visible()) == 1
    c.recall_register(3)
    assert len(c.plots.visible()) == 2
    for bad in (0, 11, "x"):
        with pytest.raises(ValueError, match="1 to 10"):
            c.save_register(bad)
    with pytest.raises(ValueError, match="empty"):
        c.recall_register(4)
    c.cmd_register(["list"])
    c.cmd_preset(["list"])
    out = capsys.readouterr().out
    assert "3" in out and "factory: Spectrum" in out
    c.delete_register(3)
    assert c.registers() == []

def test_auto_couple_hands_the_sweep_time_rbw_vbw_and_ref_level_back(capture, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_autocouple = Console.cmd_autocouple
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    assert c.plots.get(pid).settings()["vbw"] == "auto" and not c.model.sweep_auto
    manual = c.get_state()["sweep"]
    c.set_plot(pid, "rbw", "50")
    c.set_plot(pid, "vbw", "3")
    c.set_plot(pid, "ref_level", "-10")
    c.setting("sweep", "20")
    assert c.get_state()["sweep"] != manual and not c.get_state()["sweep_auto"]
    msg = c.auto_couple(pid)
    s = c.plots.get(pid).settings()
    assert (s["rbw"], s["vbw"], s["ref_level"]) == ("auto", "auto", "auto") and c.get_state()["sweep_auto"]
    assert "sweep time" in msg and "rbw" in msg
    # auto sweep: eight frames of the FFT size, so it follows the FFT size
    before = c.model.get_sweep_samples()
    c.setting("nfft_exp", 9)
    assert c.model.get_sweep_samples() > before
    c.setting("sweep", "20") # a time set by hand ends it
    assert not c.get_state()["sweep_auto"]
    c.cmd_autocouple([])
    assert "Auto coupled" in capsys.readouterr().out
    assert c.plots.get(pid).vbw_bins() == 10.0 # auto smoothing is what the plot always had

def test_traces_through_the_controller_and_console(capture, capsys):
    from pyspecan.controller.CUI.base import Controller as Console
    class Both(Recorder):
        cmd_traces = Console.cmd_traces
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Both(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    info = c.get_state()["plots"][pid]
    assert len(info["trace_colors"]) == 4
    c.set_plot(pid, "t2_mode", "max hold")
    for _ in range(3):
        c.command("next")
    plot = c.plots.get(pid)
    old = plot._traces[1]
    assert old.data is not None
    c.restart_trace(pid, 1)
    assert plot._traces[1] is not old
    with pytest.raises(ValueError, match="1 to 4"):
        c.restart_trace(pid, 7)
    c.cmd_traces([pid, "1", "restart"])
    out = capsys.readouterr().out
    assert "trace 1" in out and "max hold" in out and "* the trace markers read" in out

def test_a_limit_line_is_made_from_the_trace_and_its_points_are_editable(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    pid = c.plots.visible()[0]
    c.command("next")
    mid = c.add_marker(pid, "limit", level=-200.0) # far under the trace: FAIL
    assert dict(c.render()[pid].readout)["Limits"] == "FAIL"
    c.set_marker(pid, mid, "offset", 3.0) # 3 dB over the trace
    c.marker_action(pid, mid, "from trace")
    params = c.plots.get(pid).markers.items[mid]["params"]
    assert params["points"].count(":") >= 24
    assert dict(c.render()[pid].readout)["Limits"] == "PASS"
    c.set_marker(pid, mid, "points", "0:-300, 1000:-300") # an edited line, far under the tones
    assert dict(c.render()[pid].readout)["Limits"] == "FAIL"

def test_the_setup_blocks_say_what_can_be_changed_in_place(capture):
    kw = dict(path=str(capture), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    blocks = {b["name"]: b for b in c.get_state()["setup"]}
    cap = {e["key"]: e for e in blocks["Capture"]["edit"]}
    assert set(cap) == {"cf", "fs", "nfft_exp", "sweep"} and cap["nfft_exp"]["value"] == "8"
    trig = blocks["Trigger"]["edit"][0]
    assert trig["scope"] == "plot" and trig["kind"] == "select" and "free run" in trig["options"]
    assert {e["key"] for e in blocks["Analysis"]["edit"]} >= {"rbw", "vbw", "window"}
    assert blocks["Display"]["edit"][0]["key"] == "show" and not blocks["Input"].get("edit")
    for b in blocks.values(): # every edit is something the controller takes
        for e in b.get("edit", []):
            if e["scope"] == "global":
                c.setting(e["key"], e["value"])
            elif e["scope"] == "plot":
                c.set_plot(e["pid"], e["key"], e["value"])

def test_a_slow_block_does_not_starve_a_thread_waiting_for_the_controller():
    """A block longer than the pace leaves no sleep: the next one took the lock back before a waiting thread could (the page
    could not stop, or add a plot, while a wide sweep or a heavy plot ran)"""
    import threading
    import time

    from pyspecan.controller.playback import PlaybackMixin
    class Slow(PlaybackMixin):
        def __init__(self):
            self.lock = threading.RLock()
            self.playing = True
            self.message = ""
            self.time_show = 50
            self.sink = type("S", (), {"SEEKABLE": False})()
            self.log = type("L", (), {"info": lambda *a, **k: None})()
        def step(self):
            time.sleep(0.08) # longer than the pace
            return True
        def state_changed(self):
            pass
    s = Slow()
    stop = threading.Event()
    def run():
        while not stop.is_set() and s.tick():
            pass
    t = threading.Thread(target=run)
    t.start()
    try:
        time.sleep(0.2)
        began = time.monotonic()
        with s.lock:
            waited = time.monotonic() - began
        assert waited < 0.3, waited
    finally:
        stop.set()
        s.playing = False
        t.join(timeout=2)
