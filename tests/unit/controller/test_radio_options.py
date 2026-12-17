"""The radio's controls beyond tuning (gain and its stages, filter, reference error, DC correction, the radio's own settings),
built from what pysdrlib says the device has: in the sink, the controller, the console, SCPI and a saved state"""
import json

import pytest

pytest.importorskip("pysdrlib")

from pyspecan.config import Sink
from pyspecan.controller import scpi
from pyspecan.controller.CUI.base import Controller as Console
from pyspecan.model.model import GetModel
from test_controller import Recorder


def radio(**kw):
    return GetModel(Sink.LIVE)(device="sim", nfft=256, **kw)

def options(sink):
    return {o["key"]: o for o in sink.status()["options"]}

def test_the_options_are_what_the_radio_has():
    sink = radio().sink
    try:
        found = options(sink)
        assert {"gain", "ppm", "dc"} <= found.keys() and any(k.startswith("gain:") for k in found)
        assert "bias_t" not in found and "bandwidth" not in found and "clock" not in found # the sim has no bias-T, filter or clock choice
        stage = next(o for k, o in found.items() if k.startswith("gain:"))
        assert stage["kind"] == "number" and stage["min"] < stage["max"] and stage["unit"] == "dB"
        assert found["dc"]["kind"] == "bool" and found["dc"]["value"] is True
    finally:
        sink.close()

def test_labels_keep_their_acronyms_in_capitals():
    """pysdrlib's labels keep DDC in capitals: every view shows them"""
    sink = radio().sink
    try:
        labels = [o["label"] for o in sink.status()["options"]]
        assert not any("Ddc" in label for label in labels), labels
    finally:
        sink.close()

def test_every_control_says_where_it_belongs_and_for_whom():
    from pyspecan.model.sink.radio_options import GROUP_ORDER
    sink = radio().sink
    try:
        found = options(sink)
        assert all(o["group"] in GROUP_ORDER and isinstance(o["advanced"], bool) for o in found.values())
        assert found["gain"]["group"] == "Gain" and not found["gain"]["advanced"]
        assert found["gain_mode"]["group"] == "Gain" and not found["gain_mode"]["advanced"]
        assert found["ppm"]["group"] == "Clock" and found["ppm"]["advanced"]
        stage = next(o for k, o in found.items() if k.startswith("gain:"))
        assert stage["group"] == "Gain" and stage["advanced"] # the stages are for the experienced; the one gain is not
        assert {o["group"] for k, o in found.items() if k.startswith("set:ddc")} <= {"DDC"}
    finally:
        sink.close()

def test_every_option_can_be_set_and_reads_back():
    sink = radio().sink
    try:
        sink.set_option("gain", "0.25")
        assert float(options(sink)["gain"]["value"]) == pytest.approx(0.25, abs=0.05)
        name = next(k for k in options(sink) if k.startswith("gain:"))
        sink.set_option(name, 12)
        assert options(sink)[name]["value"] == pytest.approx(12, abs=2) # the radio snaps to its steps
        sink.set_option("gain", "auto") # pysdrlib's find_gain
        sink.set_option("ppm", "2.5")
        assert options(sink)["ppm"]["value"] == 2.5
        sink.set_option("dc", "off")
        assert sink.dev.dc_correction is False and options(sink)["dc"]["value"] is False
        sink.set_option("dc", True)
        assert sink.dev.dc_correction is True
    finally:
        sink.close()

def test_what_the_radio_refuses_is_said():
    sink = radio().sink
    try:
        with pytest.raises(ValueError, match="no control"):
            sink.set_option("nope", 1)
        with pytest.raises(ValueError, match="no setting"):
            sink.set_option("set:nope", 1)
        with pytest.raises(ValueError):
            sink.set_option("gain", "loud") # not a gain
        with pytest.raises(ValueError, match="on or off"):
            sink.set_option("dc", "maybe")
        with pytest.raises(Exception, match="no adjustable"):
            sink.set_option("bandwidth", "1M")
    finally:
        sink.close()

def test_dc_correction_is_the_radios_and_follows_the_flag():
    for kw, want in (({}, True), ({"no_dc_block": True}, False)):
        sink = radio(**kw).sink
        try:
            assert sink.dev.dc_correction is want
        finally:
            sink.close()

def test_gain_and_options_given_at_the_start_are_applied():
    sink = radio(gain="0.25", option=["ppm=3", "dc=off"]).sink
    try:
        assert float(options(sink)["gain"]["value"]) == pytest.approx(0.25, abs=0.05)
        assert options(sink)["ppm"]["value"] == 3.0 and sink.dev.dc_correction is False
    finally:
        sink.close()
    with pytest.raises(ValueError, match="--option"):
        radio(option=["nokey"])
    with pytest.raises(ValueError, match="bandwidth=1000000.0"): # a radio that cannot stops the start, saying which
        radio(option=["bandwidth=1M"])

def test_the_controller_sets_options_and_says_what_it_did():
    c = Recorder(radio(), nfft=256)
    try:
        c.setting("radio:ppm", "1.5")
        assert c.message == "ppm 1.5" and options(c.sink)["ppm"]["value"] == 1.5
        c.set_radio("gain", "auto")
        c.setting("radio:dc", "off")
        assert c.message == "dc off"
        with pytest.raises(ValueError, match="no control"):
            c.setting("radio:nope", 1)
    finally:
        c.quit()

def test_a_file_has_no_radio_controls(tmp_path):
    from test_controller import FS
    path = tmp_path / "c.cf32"
    path.write_bytes(bytes(8 * 1000))
    kw = dict(path=str(path), fmt="cf32", Fs=str(FS), nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    with pytest.raises(ValueError, match="no radio"):
        c.setting("radio:ppm", 1)
    assert "radio" not in json.loads(c.save_state())["model"]

def test_a_state_brings_the_controls_back_but_not_bias_t():
    c = Recorder(radio(), nfft=256)
    try:
        c.setting("radio:ppm", "4")
        stage = next(k for k in options(c.sink) if k.startswith("gain:"))
        c.setting(f"radio:{stage}", 10)
        saved = c.save_state()
        saved_options = json.loads(saved)["model"]["radio"]
        assert saved_options["ppm"] == 4.0 and stage in saved_options and "gain" not in saved_options and "set:bias_t" not in saved_options
        c.setting("radio:ppm", 0)
        c.load_state(saved)
        assert options(c.sink)["ppm"]["value"] == 4.0
    finally:
        c.quit()

def test_the_console_lists_and_sets_the_controls(capsys):
    ctrl = _console(radio())
    try:
        assert ctrl.execute("radio ppm 2")
        out = capsys.readouterr().out
        assert "ppm 2" in out and "Reference error" in out and "DC correction" in out
        assert out.index("Gain") < out.index("Expert") < out.index("Reference error") # grouped, the expert controls last
        assert not ctrl.execute("radio nope 1")
        assert "no control" in capsys.readouterr().out
        assert not ctrl.execute("radio ppm")
    finally:
        ctrl.quit()

def _console(model):
    from pyspecan.view.CUI.base import View
    return Console(model, View(), nfft=256)

def test_scpi_reads_and_sets_a_control():
    c = Recorder(radio(), nfft=256)
    s = scpi.Scpi(c)
    try:
        s.execute('RAD:OPT "ppm",3')
        assert s.execute('SENS:RAD:OPT? "ppm"') == "3"
        assert s.execute('SENS:RAD:OPT? "dc"') == "1"
        s.execute('SENS:RAD:OPT "dc",0')
        assert s.execute('SENS:RAD:OPT? "dc"') == "0"
        s.execute('SENS:RAD:OPT? "nope"')
        assert s.execute("SYST:ERR?").startswith("-224")
    finally:
        c.quit()

def test_the_web_page_shows_the_radios_controls_and_sets_them():
    import socket
    import subprocess
    import sys
    import time

    sync_api = pytest.importorskip("playwright.sync_api")
    httpx = pytest.importorskip("httpx")
    pytest.importorskip("fastapi")
    from test_web_browser import ROOT, _browser

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    import os
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.Popen([sys.executable, "-m", "pyspecan", "-v", "web", "-p", str(port), "-s", "live", "-d", "sim"],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/api/status")
                break
            except Exception:
                time.sleep(0.1)
        with sync_api.sync_playwright() as p:
            browser = _browser(p)
            pg = browser.new_page(viewport={"width": 1400, "height": 900})
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.goto(f"http://127.0.0.1:{port}/")
            pg.wait_for_selector("#controls [data-opt='ppm']", state="attached")
            assert pg.locator("#gain-basic [data-opt='gain']").is_visible() # the gain is where a newcomer looks
            assert not pg.locator("#controls [data-opt='ppm']").is_visible() # the reference error is folded under Expert
            modes = pg.locator("#seg-gain button").all_inner_texts()
            assert modes[0] == "Manual" and pg.locator("#seg-gain button[aria-pressed=true]").inner_text() == "Manual", modes
            pg.locator("#radio-adv > summary").click()
            assert pg.locator("#radio-adv > summary").inner_text() == "Expert"
            assert pg.locator("#controls [data-opt='dc']").is_checked()
            labels = pg.locator("#controls .opt-row label").all_inner_texts()
            assert "Gain" in labels and "DC correction" in labels and any("gain" in t.lower() and "dB" in t for t in labels)
            assert not any("Ddc" in t for t in labels)
            assert {"Enabled", "Bandwidth", "Rejection"} <= set(labels), labels # the DDC's settings, under their heading
            headings = [h.title() for h in pg.locator("#radio-adv-body .opt-group > h4").all_inner_texts()]
            assert headings[:2] == ["Clock", "Ddc"] or "Clock" in headings, headings
            xs = {round(pg.locator(f"#controls [data-opt='{k}']").bounding_box()["x"]) for k in ("ppm", "set:ddc_bandwidth")}
            assert len(xs) == 1, xs # the controls of a fold share a column
            pg.fill("#controls [data-opt='ppm']", "3.5")
            pg.press("#controls [data-opt='ppm']", "Enter")
            pg.locator("#controls [data-opt='dc']").uncheck()
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                status = httpx.get(f"http://127.0.0.1:{port}/api/instrument").json()
                if status["model"]["radio"].get("ppm") == 3.5 and status["model"]["radio"].get("dc") is False:
                    break
                time.sleep(0.1)
            assert status["model"]["radio"]["ppm"] == 3.5 and status["model"]["radio"]["dc"] is False
            assert errors == []
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=10)

def test_an_input_that_clips_or_is_too_strong_is_called_overload():
    sink = radio().sink
    try:
        sink.next(2048)
        live = sink.live_status()
        assert live["peak_dbfs"] is not None and live["clip"] < 1e-4 and live["overload"] is None and live["idle"] is False
        sink.clip = 0.02 # 2% of the samples at full scale
        assert "clipping" in sink.live_status()["overload"] and "lower the gain" in sink.live_status()["overload"]
        sink.clip, sink.peak = 0.0, 0.5 # -6 dBFS, and the unit says what it should be given
        sink._cal = {"offset": 0.0, "max_input_dbm": -30.0}
        assert "above the -30 dBm" in sink.live_status()["overload"]
        sink._cal = {"offset": -60.0, "max_input_dbm": -30.0}
        assert sink.live_status()["overload"] is None
    finally:
        sink.close()

def test_the_options_are_not_asked_of_the_radio_again_until_they_are_old_or_changed():
    sink = radio().sink
    try:
        first = sink.options()
        assert sink.options() is first # cached
        sink.set_option("ppm", 1)
        again = sink.options()
        assert again is not first and {o["key"]: o for o in again}["ppm"]["value"] == 1.0
        sink._opts = (sink._opts[0] - sink.OPTIONS_TTL - 1, sink._opts[1])
        assert sink.options() is not again
    finally:
        sink.close()

def test_the_last_seconds_can_be_kept_and_saved_with_a_note(tmp_path):
    import numpy as np

    from pyspecan.controller.keeper import Keeper

    keep = Keeper(0.5)
    fs = 1000.0
    for k in range(10):
        keep.feed(np.full(100, k, np.complex64), fs, 1e6) # 0.1 s each: only the last 0.5 s stay
    assert keep.held_seconds() == pytest.approx(0.5, abs=0.11) and keep.ring[0][0].real >= 4
    keep.feed(np.zeros(100, np.complex64), fs, 1e6, contiguous=False) # samples lost: what came before does not join
    assert keep.held == 100
    path = keep.write(keep.snapshot(), tmp_path / "event", "a spur at 2 s")
    meta = json.loads((tmp_path / "event.sigmf-meta").read_text())
    assert path.endswith("sigmf-data") and meta["global"]["core:description"] == "a spur at 2 s"
    assert meta["global"]["core:sample_rate"] == fs
    with pytest.raises(ValueError, match="nothing is kept"):
        Keeper(1).snapshot()
    big = Keeper(1e6) # a rate too high for the time: it holds nothing, says why once, and holds again when the rate is lower
    assert big.feed(np.zeros(10, np.complex64), 1e6, 0.0) is True and "more than" in big.refused and big.held == 0
    assert big.feed(np.zeros(10, np.complex64), 1e6, 0.0) is False
    with pytest.raises(ValueError, match="more than"):
        big.snapshot()
    big.seconds = 1.0
    assert big.feed(np.zeros(10, np.complex64), 1e6, 0.0) is True and big.refused == "" and big.held == 10

def test_the_controller_keeps_while_playing_and_saves_on_request(tmp_path):
    kw = dict(keep=1.0, record_dir=str(tmp_path))
    c = Recorder(radio(), nfft=256, **kw)
    try:
        with pytest.raises(ValueError, match="start with --keep"):
            Recorder(radio(), nfft=256).save_buffer()
        c.command("next")
        c.command("next")
        assert c.keeper.held > 0 and "kept" in c.get_status()
        c.setting("record_note", "ringing at 100k")
        path = c.save_buffer()
        assert path.startswith(str(tmp_path)) and json.loads(path.replace("-data", "-meta") and open(path.replace("-data", "-meta")).read())["global"]["core:description"] == "ringing at 100k"
        assert c.get_state()["record_note"] == "ringing at 100k" and c.get_state()["keep"] == 1.0
    finally:
        c.quit()


# --- several receive channels --- #
def two(**kw):
    model = radio(arg=["channels=2"], **kw)
    model.sink.dev.configure(channel_db=[0, -20]) # channel 1 is 20 dB weaker
    return model

def test_a_radio_with_two_channels_offers_the_choice_and_the_controls_follow_it():
    sink = two().sink
    try:
        found = options(sink)
        assert list(found["channel"]["choices"]) == ["0", "1"] and found["channel"]["value"] == "0"
        sink.set_option("gain:" + next(k[5:] for k in found if k.startswith("gain:")), 10)
        sink.set_option("channel", "1")
        assert sink.channel == 1 and sink.dev.rx_channels == (1,) and options(sink)["channel"]["value"] == "1"
        stage = next(k for k in options(sink) if k.startswith("gain:"))
        assert options(sink)[stage]["value"] != 10 # channel 1 has its own gain
        assert sink.live_status()["channel"] == 1
        with pytest.raises(ValueError, match="0-1"):
            sink.set_option("channel", 2)
    finally:
        sink.close()

def test_the_channel_shown_is_the_one_read():
    levels = {}
    for ch in (0, 1):
        sink = two(channel=ch).sink
        try:
            sink.set_option("gain", "0.5")
            for _ in range(3):
                sink.next(4096)
            levels[ch] = sink.peak
        finally:
            sink.close()
    assert levels[1] < levels[0] / 10 # channel_db=[0, -20]

def test_a_radio_with_one_channel_has_no_choice():
    sink = radio().sink
    try:
        assert "channel" not in options(sink)
    finally:
        sink.close()

def test_switching_channel_while_streaming_reads_the_other_one():
    sink = two().sink
    try:
        sink.set_option("gain", "0.5")
        for _ in range(3):
            sink.next(4096)
        strong = sink.peak
        sink.set_option("channel", "1")
        for _ in range(3):
            assert sink.next(4096) or True
        assert sink.peak < strong / 5
    finally:
        sink.close()

def test_an_lo_offset_is_kept_through_retunes():
    sink = radio(Fs="1M", cf="100M", lo_offset="1.5M").sink
    try:
        assert options(sink)["lo_offset"]["value"] == 1.5e6 and sink.dev.get_rx_freq() == 100e6
        sink.set_cf(100.01e6) # a step the DDC could pan to, which would undo the offset
        assert sink.dev.get_rx_lo_offset() == 1.5e6 and sink.dev.get_rx_freq() == pytest.approx(100.01e6)
        sink.set_option("lo_offset", "-750k")
        assert options(sink)["lo_offset"]["value"] == -750e3 and sink.get_cf() == pytest.approx(100.01e6)
        sink.set_option("lo_offset", "")
        assert options(sink)["lo_offset"]["value"] == 0.0
    finally:
        sink.close()

def test_an_overload_is_marked_on_every_plot():
    c = Recorder(radio(), nfft=256)
    try:
        c.sink.next(2048)
        assert ("Input", "OVERLOAD") not in next(iter(c.render().values())).readout
        c.sink.clip = 0.05
        assert all(("Input", "OVERLOAD") in f.readout for f in c.render().values())
    finally:
        c.sink.close()

def test_the_tracking_headroom_says_which_gain_modes_use_it():
    sink = radio().sink
    try:
        found = options(sink)
        assert found["headroom_db"]["when"] == ["gain_mode", "track", "track-clip"]
        assert "when" not in found["gain_mode"]
    finally:
        sink.close()

def test_the_server_says_which_controls_the_gain_mode_leaves_unused():
    sink = radio().sink
    try:
        sink.set_option("gain_mode", "manual")
        found = options(sink)
        assert "inactive" not in found["gain"] and found["headroom_db"]["inactive"] == "Used when Gain mode is track or track-clip"
        sink.set_option("gain_mode", "track")
        found = options(sink)
        assert "inactive" not in found["headroom_db"]
        assert found["gain"]["inactive"].startswith("Used when Gain mode is manual")
        stage = next(o for k, o in found.items() if k.startswith("gain:"))
        assert stage["inactive"].startswith("Used when Gain mode is manual")
    finally:
        sink.close()

def test_a_control_the_radio_snaps_says_so_and_a_tuning_the_radio_cannot_do_too():
    c = Recorder(radio(), nfft=256)
    try:
        sink = c.sink
        sink.set_option("ppm", "1")
        assert "note" not in options(sink)["ppm"]
        sink._notes["ppm"] = "asked 1, got 2" # what a radio that rounds it would say
        sink._opts = None
        assert options(sink)["ppm"]["note"] == "asked 1, got 2"
        sink.set_option("ppm", "1")
        sink._opts = None
        assert "note" not in options(sink)["ppm"]
        c.setting("fs", "3M")
        assert c.get_state()["notes"] == {}
        c.model.get_fs = lambda: 2_000_000.0 # a radio that has only 2 MHz
        c.setting("fs", "3M")
        assert c.get_state()["notes"]["fs"].startswith("asked 3") and "got 2" in c.get_state()["notes"]["fs"]
        del c.model.get_fs
        c.setting("fs", "3M")
        assert c.get_state()["notes"] == {}
    finally:
        c.sink.close()

def test_levels_stay_on_one_scale_while_the_gain_is_tracked():
    """Tracking moves the gain between blocks and inside one: a signal that stays does not move the trace"""
    import numpy as np
    from pysdrlib.base.stream import Event, RxMeta
    sink = radio().sink
    try:
        def meta(start, *changes): # a block of 200 samples that began at `start` dB, then [(offset, total gain from there)]
            return RxMeta(index=0, count=200, freq=100e6, rate=1e6, gain_start_db=start, gain_end_db=changes[-1][1] if changes else start,
                          events=tuple(Event(at, "gain", db) for at, db in changes))
        sink._gain_tracks, sink._cal = True, {"offset": None}
        x = np.ones(200, dtype=np.complex64)
        assert np.array_equal(sink._on_one_gain(x, meta(20.0), 0), x)       # where the scale begins
        y = sink._on_one_gain(x, meta(20.0, (100, 14.0)), 0)                # the gain fell 6 dB inside the block
        assert np.allclose(y[:100], 1) and np.allclose(y[100:], 10 ** (6 / 20), rtol=1e-4)
        assert np.all(x == 1)                                               # as received still, for clipping and recording
        z = sink._on_one_gain(x, meta(14.0), 0)                             # the next block, still at 14 dB
        assert np.allclose(z, 10 ** (6 / 20), rtol=1e-4)
        w = sink._on_one_gain(x, meta(14.0, (50, 20.0)), 20)                # 20 samples dropped: the change is at 30 of what is shown
        assert len(w) == 180 and np.allclose(w[:30], 10 ** (6 / 20), rtol=1e-4) and np.allclose(w[30:], 1)
        # a change in samples the newest-block read skipped has no event: the block says the gain it began at
        assert np.allclose(sink._on_one_gain(x, meta(8.0), 0), 10 ** (12 / 20), rtol=1e-4)
        sink._cal = {"offset": -50.0}                                       # a radio that calibrates its levels follows the gain itself
        assert np.array_equal(sink._on_one_gain(x, meta(5.0), 0), x)
        sink._cal = {"offset": None}
        sink._gain_ref = 20.0
        sink.forget_gain()                                                  # a gain set by hand starts the scale again
        sink._gain_tracks = False
        assert np.array_equal(sink._on_one_gain(x, meta(5.0), 0), x)
    finally:
        sink.close()

def test_a_radio_plugged_in_or_taken_out_is_in_the_list_and_the_views_are_told(monkeypatch):
    """pysdrlib's RadioBrowser, started the first time the radios are asked for: its list is shown, and each change counted"""
    import pysdrlib
    from pysdrlib.targets import Radio

    from test_controller import Recorder
    here = [Radio("A radio", "hackrf@1", "attached", "hackrf", "1", None)]
    monkeypatch.setattr(pysdrlib.targets, "discover", lambda **kwargs: list(here))
    kw = dict(device="none", nfft=256)
    c = Recorder(GetModel(Sink.LIVE)(**kw), **kw)
    sink, told = c.model.sink, []
    monkeypatch.setattr(c, "state_changed", lambda: told.append(True))
    try:
        assert sink._radio_watch is None                                   # nobody has asked
        assert [r["target"] for r in sink.radios()] == ["hackrf@1"]
        seen = sink.status()["radios_seen"]
        c.watch_radios()
        told.clear()
        here.append(Radio("Another", "hackrf@2", "attached", "hackrf", "2", None))
        sink._radio_watch.refresh()
        assert sink.status()["radios_seen"] > seen
        c.watch_radios()
        c.watch_radios()
        assert told == [True]                                              # once for a change, with nothing playing
        assert [r["target"] for r in sink.radios()] == ["hackrf@1", "hackrf@2"]
        watch = sink._radio_watch
        sink.set_device("none")                                            # another radio: still watching
        assert sink._radio_watch is watch
    finally:
        sink.close()
    assert sink._radio_watch is None

def test_a_long_block_is_shown_as_it_arrives_from_the_left():
    from test_controller import Recorder
    kw = dict(device="sim", nfft=1024, Fs="200k")
    c = Recorder(GetModel(Sink.LIVE)(**kw), **kw)
    try:
        c.step()                         # a short block first: the PSD has a whole frame to paint over
        c.setting("sweep", 900)          # 0.9 s of samples a block
        c.ticks.clear()
        c.step()
        parts = [f for f, _ in c.ticks[:-1]]
        assert len(parts) >= 3, len(c.ticks)    # the parts, then the whole block
        shown = [dict(next(iter(f.values())).readout).get("Progress") for f in parts]
        assert all(s and s.endswith("% of the sweep time") for s in shown) and int(shown[0].split("%")[0]) < int(shown[-1].split("%")[0])
        ax = next(iter(parts[-1].values())).axes[0]
        assert any(m.kind == "vline" for m in ax.markers)                    # where it has got to
        whole = next(iter(c.ticks[-1][0].values()))
        assert "Progress" not in dict(whole.readout)
    finally:
        c.sink.close()

def test_a_sweep_runs_on_another_channel_that_tunes_on_its_own():
    from types import SimpleNamespace

    import numpy as np
    sink = radio().sink
    try:
        real = sink.dev
        caps = SimpleNamespace(shared={"freq": "device"}, channels={"rx": 2})
        sink.dev = SimpleNamespace(caps=caps)
        assert sink.sweep_channel() is None                 # two channels on one tuner: a sweep would retune the streaming one
        caps.shared = {"freq": "channel"}
        assert sink.sweep_channel() == 1                    # their own: the other one sweeps
        sink.dev = SimpleNamespace(caps=SimpleNamespace(shared={"freq": "channel"}, channels={"rx": 1}))
        assert sink.sweep_channel() is None                 # one channel: nothing else
        used = []
        def sweep(freqs, count, timeout, meta, on_drop, offset, channel, gain, like):
            used.append((channel, gain, like))
            for f in freqs:
                yield f, np.ones(count, dtype=np.complex64), SimpleNamespace(dropped=0, overload=None, clip=0.0)
        sink.dev = SimpleNamespace(caps=SimpleNamespace(shared={"freq": "channel"}, channels={"rx": 2}), sweep=sweep, is_controller=True,
                                   state={"rx": False},
                                   get_rx_gain=lambda channel: 0.5, get_rx_context=lambda ch: None)
        got = sink.sweep([1e6, 2e6], 64, aside=True)
        assert [f for f, _ in got] == [1e6, 2e6] and used == [(1, 0.5, sink.channel)] and sink.aside is None # a stopped stream carries nothing
        sink.dev.state, sink.dev.rx_channels = {"rx": True}, (0, 1) # pysdrlib added it to the running stream: it is kept
        sink.sweep([1e6], 64, aside=True)
        assert sink.aside == 1
        sink.aside = None
        sink.sweep([1e6], 64)
        assert used[2:] == [(sink.channel, None, None)] and sink.aside is None
        sink.dev = real
    finally:
        sink.dev = real
        sink.close()
