"""A radio hosted by a pysdrlib server (tcp://host:port/<id>), against a local server hosting pysdrlib's simulated radio"""
import socket
import subprocess
import sys
import time

import numpy as np
import pytest

pytest.importorskip("zmq")
pysdrlib = pytest.importorskip("pysdrlib")
remote = pytest.importorskip("pysdrlib.remote")

from pyspecan.config import Sink
from pyspecan.controller.base import Controller


class Recorder(Controller):
    def __init__(self, model, **kwargs):
        super().__init__(model, None, **kwargs)
        self.ticks = []
    def deliver(self, frames, status):
        self.ticks.append(frames)
from pyspecan.model.model import GetModel


@pytest.fixture(scope="module")
def server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    address = f"tcp://127.0.0.1:{port}"
    proc = subprocess.Popen([sys.executable, "-m", "pysdrlib", "server", "--bind", address, "--devices", "sim", "--open", "sim", "--no-shm"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) # a pipe nobody reads fills, and then the server blocks (Windows: at 4 KB)
    try:
        for _ in range(100):
            try:
                with remote.Client(address, 1.0) as c:
                    if c.list():
                        break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.skip("could not start a pysdrlib server")
        yield address
    finally:
        proc.terminate()
        stop(proc)

def stop(proc):
    """End a server process; one that does not exit (a slow Windows runner) is killed"""
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=10)

def hosted(address):
    with remote.Client(address, 2.0) as c:
        return {d["id"]: d for d in c.list()}

def short(address):
    """How pysdrlib writes a server in a target: tcp://127.0.0.1:5556 -> 127.0.0.1:5556"""
    return pysdrlib.targets.short(address)

def make(address, ident="sim-0", **kw):
    return GetModel(Sink.LIVE)(device=f"{address}/{ident}", nfft=256, **kw)

def test_a_hosted_radio_nobody_controls_can_be_watched_but_not_tuned(server):
    sink = make(server).sink
    try:
        assert sink.ready() and not sink.controlling and sink.hosted
        assert sink.get_fs() > 0 and sink.get_cf() > 0 # what the radio is set to
        with pytest.raises(ValueError, match="--claim"):
            sink.set_fs("2M")
        with pytest.raises(ValueError, match="--claim"):
            sink.set_cf("90M")
        with pytest.raises(RuntimeError, match="not receiving"): # nobody started it
            sink.next(1024)
    finally:
        sink.close()
    assert "sim-0" in hosted(server) # watching left it hosted

def test_claiming_tunes_and_streams_and_closing_leaves_it_hosted_and_free(server):
    model = make(server, claim=True, Fs="2M", cf="90M")
    sink = model.sink
    try:
        assert sink.controlling and sink.dev.state["rx"]
        assert sink.get_fs() == 2e6 and sink.get_cf() == 90e6
        assert sink.next(4096) and sink.samples.dtype == np.complex64 and len(sink.samples) == 4096
        model.set_fs("1M")
        assert sink.get_fs() == 1e6
        assert hosted(server)["sim-0"]["controlled"] and hosted(server)["sim-0"]["state"]["rx"]
    finally:
        sink.close()
    info = hosted(server)["sim-0"]
    assert not info["controlled"] and not info["state"]["rx"] # still hosted, stopped, nobody in control
    make(server, claim=True).sink.close() # so it can be claimed again right away

def test_plots_run_on_a_remote_radio(server):
    model = make(server, claim=True, Fs="1M", cf="100M")
    c = Recorder(model, nfft=256, layout_items=["PSD", "Spectrogram"])
    try:
        c.command("next")
        frames = c.ticks[-1]
        assert len(frames) == 2 and all(f.axes for f in frames.values())
        assert c.source.freq_range() == (99.5e6, 100.5e6)
        c.add_marker("p1", "channel", freq="100M", bw="100k") # markers measure a remote radio like any other
        assert c.ticks[-1]["p1"].table.rows[0].cells[1] == "channel"
    finally:
        c.quit() # detaches
    assert not hosted(server)["sim-0"]["controlled"] and not hosted(server)["sim-0"]["state"]["rx"]

def test_targets_name_a_radio_on_a_server_however_it_is_written(server):
    from pyspecan.model.sink.radios import remote_target
    t = remote_target("192.0.2.10/hackrf-0")
    assert t.server == "tcp://192.0.2.10:5555" and t.device == "hackrf-0"
    assert remote_target("tcp://192.0.2.10:5556").device is None # the server picks
    assert remote_target("hackrf@a06") is None and remote_target("auto") is None and remote_target(None) is None
    for name in (f"{server}/sim-0", f"{short(server)}/sim-0"): # with or without the scheme
        sink = GetModel(Sink.LIVE)(device=name, nfft=256).sink
        try:
            assert sink.remote and sink.hosted and sink.server == server and sink.dev.id == "sim-0"
        finally:
            sink.close()
    with pytest.raises(pysdrlib.err.NoDevice):
        make(server, ident="sim-99")

@pytest.mark.parametrize("bad", ["tcp:/hackrf", "://host:5555", "tcp://", "tcp://host:5555/a/b"])
def test_malformed_targets_fail_clearly(bad):
    from pyspecan.model.sink.radios import remote_target
    with pytest.raises(ValueError):
        remote_target(bad)

def test_watching_an_idle_radio_says_how_to_start_it(server):
    sink = make(server).sink
    try:
        with pytest.raises(RuntimeError, match="claim it"):
            sink.next(1024)
    finally:
        sink.close()


# --- finding radios: --list, and picking one when none is named --- #
def start_server(*extra):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    address = f"tcp://127.0.0.1:{port}"
    proc = subprocess.Popen([sys.executable, "-m", "pysdrlib", "server", "--bind", address, "--devices", "sim", "--no-shm", *extra],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) # a pipe nobody reads fills, and then the server blocks (Windows: at 4 KB)
    for _ in range(100):
        try:
            with remote.Client(address, 1.0) as c:
                c.types()
                return address, proc
        except Exception:
            time.sleep(0.1)
    proc.terminate()
    pytest.skip("could not start a pysdrlib server")

@pytest.fixture
def empty_server():
    address, proc = start_server() # hosts nothing, can open a sim
    yield address
    proc.terminate()
    stop(proc)

def test_list_shows_hosted_radios_with_the_option_that_picks_each(server):
    from pyspecan.model.sink.radios import list_devices
    text = "\n".join(list_devices(server))
    assert f"-s live -d {short(server)}/sim-0" in text and "--claim" in text and "free" in text and "idle" in text
    assert f"-d {short(server)}/sim\n" in text + "\n" # the type it can open
    assert "attached to this machine" in text
    with pytest.raises(ValueError):
        list_devices("tcp:/bad")

def test_list_cli_flag_prints_and_exits(server, capsys, monkeypatch):
    from pyspecan._internal import main as m
    m._main(m.parse_args(["--list", "-d", server]))
    assert f"{short(server)}/sim-0" in capsys.readouterr().out
    m._main(m.parse_args(["--list", "-d", f"{short(server)}/sim-0"])) # a radio on it: that server's
    assert f"on the server {short(server)}:" in capsys.readouterr().out
    m._main(m.parse_args(["--list", "--remote", server])) # --remote names the server too
    assert f"{short(server)}/sim-0" in capsys.readouterr().out

def test_a_remote_radio_is_named_by_its_id_and_resume_forgets_the_pause(server):
    sink = make(server).sink
    try:
        assert sink.name == "sim-0"
        sink.dropped = sink.skipped = 5
        sink.resume()
        assert sink.dropped == sink.skipped == 0
    finally:
        sink.close()

def test_a_server_address_alone_picks_a_radio(server):
    """pysdrlib's `open("server/", watch=True)`: the radio it hosts, to watch, and with --claim one nobody controls"""
    first = make(server, claim=True).sink             # free, so claimed
    try:
        assert first.dev.id == "sim-0" and first.controlling and first.hosted
        watcher = make(server).sink                   # it has a controller: still the one to watch
        try:
            assert watcher.dev.id == "sim-0" and watcher.hosted and not watcher.controlling
        finally:
            watcher.close()
        with pytest.raises(pysdrlib.err.Busy):
            make(server, claim=True)                  # nothing free to take
    finally:
        first.close()

def test_launching_with_just_the_server_address_connects(server, capsys):
    sink = GetModel(Sink.LIVE)(device=server, claim=True, nfft=256).sink
    try:
        assert sink.controlling and sink.hosted and sink.next(2048)
        assert "using sim-0" in capsys.readouterr().out
    finally:
        sink.close()
    assert not hosted(server)["sim-0"]["controlled"]

def test_a_new_radio_opened_through_an_empty_server_is_closed_with_us(empty_server):
    sink = GetModel(Sink.LIVE)(device=empty_server, claim=True, nfft=256).sink
    try:
        assert sink.controlling and not sink.hosted # opened for us
        assert len(hosted(empty_server)) == 1 and sink.next(2048)
    finally:
        sink.close()
    assert hosted(empty_server) == {} # and gone with us

@pytest.mark.parametrize("device", ["", "/sim"])
def test_a_radio_opened_through_a_server_without_claim_is_set_up_and_only_watched(empty_server, device, capsys):
    sink = GetModel(Sink.LIVE)(device=empty_server + device, Fs="1M", cf="100M", nfft=256).sink
    try:
        assert not sink.controlling and not sink.hosted and sink.get_fs() == 1e6 and sink.get_cf() == 100e6 # tuned as asked
        (radio,) = hosted(empty_server).values()
        assert not radio["controlled"]
        assert "claim it to start it" in capsys.readouterr().out
        sink.claim_control()
        assert sink.controlling and sink.next(2048)
    finally:
        sink.close()
    assert hosted(empty_server) == {} # still ours to close

def test_no_device_named_uses_the_first_radio_found(monkeypatch, capsys):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: [pysdrlib.DeviceInfo(driver="sim", label="Simulated radio 0"), pysdrlib.DeviceInfo(driver="sim", label="Simulated radio 1")])
    for name in (None, "auto"):
        sink = GetModel(Sink.LIVE)(device=name, nfft=256).sink
        try:
            assert sink.ready() and sink.next(2048) and sink.samples.dtype == np.complex64
            assert "using Simulated radio 0 (1 more" in capsys.readouterr().out
        finally:
            sink.close()

def test_nothing_attached_starts_without_a_radio_and_says_what_to_do(monkeypatch, capsys):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: [])
    sink = GetModel(Sink.LIVE)(device=None, nfft=256).sink
    assert not sink.ready() and "--list" in sink.note and "--list" in capsys.readouterr().out
    with pytest.raises(pysdrlib.err.NoDevice): # asked for again while running: that is an error
        sink.set_device("auto")

def test_device_none_opens_nothing_until_one_is_chosen(monkeypatch):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: pytest.fail("looked for a radio"))
    c = Recorder(GetModel(Sink.LIVE)(device="none", cf="100M", nfft=256), nfft=256)
    sink = c.sink
    try:
        state = c.get_state()
        assert not state["ready"] and state["radio"]["control"] == "none" and state["radio"]["device"] == "no radio"
        for cmd in ("start", "claim", "record", "reconnect"):
            if cmd == "reconnect":
                c.command(cmd) # nothing to connect to again: still none
            else:
                with pytest.raises(ValueError):
                    c.command(cmd)
        c.setting("fs", "2M") # kept for the radio chosen next, as --cf is
        c.add_plot("Sweep")
        c.setting("device", "sim")
        assert sink.ready() and sink.get_cf() == 100e6 and sink.get_fs() == 2e6 and sink.next(2048)
        c.setting("device", "none")
        assert not sink.ready() and c.message == "no radio"
    finally:
        sink.close()

def _dead_address():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"tcp://127.0.0.1:{s.getsockname()[1]}" # nothing listens there

def test_known_servers_are_used_when_nothing_is_attached(server, monkeypatch, capsys):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: [])
    dead = _dead_address()
    sink = GetModel(Sink.LIVE)(device=None, servers=f"{dead}, {server}", claim=True, nfft=256).sink
    try:
        assert sink.remote and sink.server == server and sink.next(2048) # the dead one was skipped
        assert "using sim-0" in capsys.readouterr().out or sink.dev.id == "sim-0"
        targets = [c["target"] for c in sink.radios()]
        assert f"{short(server)}/sim-0" in targets and None in targets # the dead server is listed as not answering
    finally:
        sink.close()
    monkeypatch.setenv("PYSPECAN_SERVERS", server)
    sink = GetModel(Sink.LIVE)(device="auto", nfft=256).sink
    try:
        assert sink.server == server
    finally:
        sink.close()
    monkeypatch.setenv("PYSPECAN_SERVERS", dead)
    sink = GetModel(Sink.LIVE)(device=None, nfft=256).sink
    assert not sink.ready() and dead in sink.note

def test_a_local_radio_comes_before_the_known_servers(server, monkeypatch):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: [pysdrlib.DeviceInfo(driver="sim", label="Simulated radio 0")])
    sink = GetModel(Sink.LIVE)(device=None, servers=server, nfft=256).sink
    try:
        assert not sink.remote
    finally:
        sink.close()

def test_known_servers_must_be_addresses():
    from pyspecan.model.sink.radios import parse_servers
    assert parse_servers(" tcp://a:1 ,tcp://b:2/, tcp://a:1") == ["tcp://a:1", "tcp://b:2"]
    assert parse_servers("radiohost a:1") == ["tcp://radiohost:5555", "tcp://a:1"] # as pysdrlib writes them: host[:port]
    assert parse_servers("") == []
    for bad in ("tcp://a:1/sim-0", "radiohost/sim-0", "hackrf@a06"):
        with pytest.raises(ValueError):
            parse_servers(bad)

def test_list_shows_every_known_server(server, empty_server, monkeypatch, capsys):
    from pyspecan._internal import main as m
    dead = _dead_address()
    m._main(m.parse_args(["--list", "--servers", f"{server},{dead}", "-d", empty_server]))
    out = capsys.readouterr().out
    assert f"{short(server)}/sim-0" in out and f"on the server {short(empty_server)}" in out and f"{short(dead)}: not answering" in out

def test_a_driver_name_and_serial_still_pick_the_radio(monkeypatch):
    seen = []
    real = pysdrlib.open
    monkeypatch.setattr(pysdrlib, "open", lambda what, **k: (seen.append((what, k)), real("sim"))[1])
    sink = GetModel(Sink.LIVE)(device="sim", serial="ABC123", nfft=256).sink
    sink.close()
    assert seen == [("sim", {"serial": "ABC123"})]


# --- controlling a hosted radio from the program --- #
def test_a_paused_viewer_hears_the_controller_set_a_control():
    address, proc = start_server("--open", "sim") # its own: the radio is left retuned
    boss = make(address, claim=True).sink
    viewer = Recorder(make(address))
    try:
        viewer.watch_controls(True)
        boss.set_cf(101e6)
        boss.set_option("ppm", 3)
        deadline = time.monotonic() + 5
        told = []
        viewer.state_changed = lambda: told.append(True)
        while time.monotonic() < deadline:
            viewer.watch_controls(True) # nothing is read: only the server's news
            found = {o["key"]: o["value"] for o in viewer.model.sink.options()}
            if found.get("ppm") == 3 and viewer.model.sink.get_cf() == 101e6:
                break
            time.sleep(0.05)
        assert told # the views were told
        assert found.get("ppm") == 3 and viewer.model.sink.get_cf() == 101e6
    finally:
        viewer.model.sink.close()
        boss.close()
        stop(proc)

def test_claim_and_release_switch_between_watching_and_controlling(server):
    ctrl = Recorder(make(server))
    try:
        assert ctrl.get_state()["radio"]["control"] == "watching"
        assert ctrl.get_state()["radio"]["can_claim"]
        ctrl.command("claim")
        assert ctrl.get_state()["radio"]["control"] == "controlling"
        ctrl.setting("cf", "100M")
        assert ctrl.sink.get_cf() == 100e6
        ctrl.command("release")
        assert ctrl.get_state()["radio"]["control"] == "watching"
        with pytest.raises(ValueError, match="claim"):
            ctrl.setting("cf", "90M")
    finally:
        ctrl.quit()

def test_a_retune_starts_the_plots_over_and_blocks_come_from_the_new_tuning(server):
    ctrl = Recorder(make(server, claim=True))
    try:
        ctrl.command("start")
        assert ctrl.tick()
        ctrl.setting("cf", "123M")
        assert ctrl.source.seq == 0 or ctrl.source._streams == {}
        assert ctrl.tick()
        assert ctrl.sink.get_cf() == 123e6
    finally:
        ctrl.quit()

def test_a_radio_retuned_by_its_controller_is_followed_by_a_viewer(server):
    ctrl = Recorder(make(server))
    try:
        owner = pysdrlib.open(f"{server}/sim-0", claim=True) # the controller, somewhere else
        try:
            if not owner.state["rx"]:
                owner.start_rx()
            owner.set_rx_freq(77e6, flush=True)
            ctrl.command("start")
            # the retune reaches a viewer as a message, so its first blocks can still carry the old frequency
            deadline = time.monotonic() + 30.0 # a slow runner
            while ctrl.sink.get_cf() != 77e6 and time.monotonic() < deadline:
                assert ctrl.tick()
            assert ctrl.sink.get_cf() == 77e6
        finally:
            owner.detach()
    finally:
        ctrl.quit()


# --- the tkGUI of a live sink --- #
def test_tk_shows_who_controls_the_radio_and_disables_tuning_while_watching(server):
    tk = pytest.importorskip("tkinter")
    pytest.importorskip("matplotlib")
    from pyspecan.config import View
    from pyspecan.controller.controller import GetController
    from pyspecan.view.view import GetView
    kw = dict(device=f"{server}/sim-0", nfft=256)
    model = GetModel(Sink.LIVE)(**kw)
    try:
        view = GetView(View.tkGUI, Sink.LIVE)(**kw)
    except tk.TclError:
        pytest.skip("no display")
    ctrl = GetController(View.tkGUI, Sink.LIVE)(model, view, **kw)
    errors = []
    view.root.report_callback_exception = lambda *a: errors.append(a)
    try:
        v = view.sink
        view.root.update()
        assert "Watching" in v.cl_lbl_status.cget("text")
        assert str(view.cl_ent_cf.cget("state")) == "disabled" and str(v.cl_btn_claim.cget("text")) == "Claim"
        ctrl.sink_ui.toggle_control() # Claim
        assert "Controlling" in v.cl_lbl_status.cget("text"), view.tb_lbl_msg.cget("text")
        assert str(view.cl_ent_cf.cget("state")) == "normal" and str(v.cl_btn_claim.cget("text")) == "Release"
        view.cl_var_cf.set("88M")
        ctrl.commit("cf")
        assert ctrl.sink.get_cf() == 88e6
        assert {"ppm", "dc"} <= v.cl_option_vars.keys() and "gain" not in v.cl_option_vars # the radio's other controls, rows of their own
        v.cl_option_vars["ppm"].set("2.5")
        ctrl.sink_ui.set_option("ppm")
        assert ctrl.sink.status()["options"][[o["key"] for o in ctrl.sink.status()["options"]].index("ppm")]["value"] == 2.5
        v.cl_option_vars["dc"].set(False)
        ctrl.sink_ui.set_option("dc")
        assert ctrl.sink.dev.dc_correction is False
        v.cl_option_vars["ppm"].set("nope")
        ctrl.sink_ui.set_option("ppm") # said, not raised
        assert "not set" in v.cl_lbl_status.cget("text")
        ctrl.sink_ui.toggle_control() # Release
        assert str(view.cl_ent_cf.cget("state")) == "disabled"
    finally:
        ctrl.quit()
    assert not errors, errors


def test_tk_lists_the_radios_in_a_thread_when_the_servers_change(server, monkeypatch):
    tk = pytest.importorskip("tkinter")
    pytest.importorskip("matplotlib")
    import threading

    from pyspecan.config import View
    from pyspecan.controller.controller import GetController
    from pyspecan.view.view import GetView
    kw = dict(device=f"{server}/sim-0", nfft=256)
    model = GetModel(Sink.LIVE)(**kw)
    try:
        view = GetView(View.tkGUI, Sink.LIVE)(**kw)
    except tk.TclError:
        pytest.skip("no display")
    ctrl = GetController(View.tkGUI, Sink.LIVE)(model, view, **kw)
    try:
        ui, gate, where = ctrl.sink_ui, threading.Event(), []
        view.root.update()
        ui.draw_cl() # the count of changes is taken as it is now
        def slow():
            where.append(threading.current_thread() is threading.main_thread())
            gate.wait(5)
            return [{"label": "new server: radio", "target": "newhost/sim"}]
        ui.ctrl.radios = slow
        monkeypatch.setattr(type(model.sink), "radios_seen", property(lambda self: 1000)) # a server came (--browse)
        ui.draw_cl() # the draw does not wait for the listing
        assert ui.fetching and "new server: radio" not in ui.choices
        gate.set()
        deadline = time.monotonic() + 5
        while ui.fetched is None and time.monotonic() < deadline:
            time.sleep(0.01)
        ui.draw_cl() # and shows it when it is there
        assert where == [False] and ui.choices == {"new server: radio": "newhost/sim"}
        assert list(view.sink.cl_cb_dev.cget("values")) == ["new server: radio"]
    finally:
        ctrl.quit()


# --- frontends: a converter above the signal mirrors the spectrum, antennas are listed --- #
import json


@pytest.fixture
def frontend_server(tmp_path):
    f = tmp_path / "frontends.json"
    f.write_text(json.dumps({"radio": [{"driver": "sim", "chain": [
        {"direction": "rx", "port": "RX2", "antenna": "ANT500", "lo": 9.75e9, "invert": True, "name": "LNB"}]}]}))
    address, proc = start_server("--frontends", str(f))
    yield address
    proc.terminate()
    stop(proc)

def test_a_radio_behind_an_inverting_converter_is_flipped_back(frontend_server):
    sink = GetModel(Sink.LIVE)(device=frontend_server, claim=True, nfft=256).sink
    try:
        assert sink.dev.spectrum_inversion and sink.inverted() and sink.status()["inverted"] # pysdrlib's read flips it, here
        assert sink.dev.get_rx_context(0).undone # and a recording says it was put right
        assert sink.next(2048)
        assert {"spectrum_inversion", "dc"} <= {o["key"] for o in sink.options()}
        sink.set_option("spectrum_inversion", "off")
        assert not sink.dev.spectrum_inversion and not sink.inverted()
    finally:
        sink.close()

def test_a_server_with_no_frontends_is_not_flipped(server):
    sink = make(server).sink
    try:
        assert not sink.inverted() and not sink.status()["inverted"]
    finally:
        sink.close()

def test_antennas_are_listed_with_what_is_fitted(frontend_server):
    sink = GetModel(Sink.LIVE)(device=frontend_server, claim=True, nfft=256).sink
    try:
        ants = sink.antennas()
        assert ants and all({"port", "antenna", "label", "selected", "inverted"} <= a.keys() for a in ants)
        assert any("ANT500" in a["antenna"] and a["inverted"] for a in ants)
        assert sink.status()["antennas"] == ants
    finally:
        sink.close()

def test_antennas_of_a_local_radio():
    sink = GetModel(Sink.LIVE)(device="sim", nfft=256).sink
    try:
        assert isinstance(sink.antennas(), list) # sim has no ports to choose: nothing listed, no error
        assert not sink.inverted()
    finally:
        sink.close()

def test_quitting_while_streaming_a_claimed_radio_is_quick_and_frees_it(server):
    c = Recorder(make(server, claim=True))
    try:
        c.start_stream()
        c.playing = True
        end = time.monotonic() + 30 # a slow runner takes a while to start streaming
        while len(c.ticks) < 3 and time.monotonic() < end:
            time.sleep(0.05)
        assert c.ticks
    finally:
        t0 = time.monotonic()
        c.quit() # also when it failed above: the radio must not stay claimed for the tests after it
    assert time.monotonic() - t0 < 10.0 and not c.thread.is_alive()
    end = time.monotonic() + 5 # the server frees it as it sees the connection close
    while hosted(server)["sim-0"]["controlled"] and time.monotonic() < end:
        time.sleep(0.05)
    assert not hosted(server)["sim-0"]["controlled"]

# --- giving the radio up while nobody watches --- #
class Unwatched(Recorder):
    """A view with nobody to show frames to, until `watched` says so"""
    watched = False
    def can_stream(self):
        return self.watched

def test_an_unwatched_hosted_radio_is_released_and_taken_again_when_somebody_watches(server):
    ctrl = Unwatched(make(server, claim=True), idle_release=1)
    ctrl.idle_after = 0.0 # no wait: the second look is past it
    try:
        assert ctrl.get_state()["radio"]["control"] == "controlling"
        ctrl.watch_idle() # starts the clock
        assert not ctrl.idled
        ctrl.watch_idle()
        assert ctrl.idled and ctrl.get_state()["radio"]["control"] == "watching" and ctrl.get_state()["radio"]["can_claim"]
        ctrl.watched = True
        ctrl.watch_idle()
        assert not ctrl.idled and ctrl.get_state()["radio"]["control"] == "controlling" and not ctrl.message
        ctrl.playing = True
        assert ctrl.tick() # and it streams again
    finally:
        ctrl.quit()

def test_a_radio_taken_while_unwatched_is_only_watched_when_somebody_comes_back(server):
    ctrl = Unwatched(make(server, claim=True), idle_release=1)
    ctrl.idle_after = 0.0
    try:
        ctrl.watch_idle(); ctrl.watch_idle()
        assert ctrl.idled
        owner = pysdrlib.open(f"{server}/sim-0", claim=True)
        try:
            ctrl.watched = True
            ctrl.watch_idle()
            assert not ctrl.idled and ctrl.get_state()["radio"]["control"] == "watching"
            assert ctrl.message.startswith("ERROR") and "taken" in ctrl.message
        finally:
            owner.detach()
    finally:
        ctrl.quit()

def test_idle_release_can_be_turned_off_and_leaves_a_recording_alone(server, tmp_path):
    ctrl = Unwatched(make(server, claim=True), idle_release=0) # 0: never
    try:
        for _ in range(3):
            ctrl.watch_idle()
        assert not ctrl.idled and ctrl.get_state()["radio"]["control"] == "controlling"
    finally:
        ctrl.quit()
    ctrl = Unwatched(make(server, claim=True), idle_release=1)
    ctrl.idle_after = 0.0
    try:
        ctrl.sink.start_record(tmp_path / "r.sigmf") # a recording needs the stream
        ctrl.watch_idle(); ctrl.watch_idle()
        assert not ctrl.idled and ctrl.get_state()["radio"]["control"] == "controlling"
        ctrl.sink.stop_record()
    finally:
        ctrl.quit()

def test_a_hosted_radios_controls_are_set_by_who_controls_it_and_dc_correction_by_anyone(server):
    viewer = make(server).sink # watching
    try:
        found = {o["key"]: o for o in viewer.status()["options"]}
        assert {"gain", "ppm", "dc"} <= found.keys() and found["dc"]["value"] is True
        with pytest.raises(ValueError, match="--claim"):
            viewer.set_option("ppm", 2) # not the radio's to change
        viewer.set_option("dc", "off") # what is read here, so a viewer can have it
        assert viewer.dev.dc_correction is False
    finally:
        viewer.close()
    sink = make(server, claim=True, option=["ppm=1.5"]).sink
    try:
        assert {o["key"]: o for o in sink.status()["options"]}["ppm"]["value"] == 1.5 # given at the start, on the server's radio
        sink.set_option("gain", "auto")
        sink.set_option("ppm", "0")
        assert hosted(server)["sim-0"]["controlled"]
    finally:
        sink.close()

def test_a_browser_calls_the_pyspecan_machine_the_server():
    from pyspecan.controller.commands import CommandMixin
    from pyspecan.controller.WEB.base import Controller as WEB
    assert WEB.HERE != "this machine" and "server" in WEB.HERE
    assert CommandMixin.HERE == "this machine"

def test_no_local_does_not_look_for_radios_here(server, monkeypatch, capsys):
    monkeypatch.setattr(pysdrlib, "find", lambda *a, **k: pytest.fail("looked for a radio here"))
    sink = GetModel(Sink.LIVE)(device=None, no_local=True, nfft=256).sink
    assert not sink.ready() and sink.radios() == []
    sink = GetModel(Sink.LIVE)(device=None, no_local=True, servers=server, claim=True, nfft=256).sink
    try:
        assert sink.remote and sink.radios()
        assert all(c["target"] is None or c["target"].startswith((short(server), "none")) for c in sink.radios())
    finally:
        sink.close()

def test_a_radio_on_a_server_has_its_status_rate_limit_and_headroom(server):
    sink = make(server, claim=True).sink
    try:
        assert sink.controlling
        status = sink.status()
        assert status["hardware"] is not None and status["hardware"]["rx_freq"] == sink.get_cf() and status["max_rate"] == sink.dev.caps.max_rate(1)
        assert not sink.rate_warning()
        sink.set_option("headroom_db", "4")
        sink.set_option("gain_mode", "track")
        assert sink.dev.get_rx_gain_mode(0) == "track" and sink.dev.get_rx_gain_headroom(0) == 4.0
        sink.dev.set_tx_quality("clean")
        assert sink.dev.get_tx_quality() == "clean"
    finally:
        sink.close()

def test_a_server_of_this_machine_is_one_server_whichever_address_names_it(monkeypatch):
    from pyspecan.model.sink import radios
    monkeypatch.setattr(pysdrlib.targets, "_own_hosts", lambda: {"localhost", "127.0.0.1", "198.51.100.7", "thishost"})
    # given as loopback, then heard announcing itself on an interface address or by name: one server
    assert radios.addresses("127.0.0.1", ["198.51.100.7", "thishost"]) == ["tcp://127.0.0.1:5555"]
    assert radios.addresses(["198.51.100.7"], "127.0.0.1") == ["tcp://198.51.100.7:5555"] # the first name given is kept
    # a server on another machine, or on another port of this one, is another server
    assert len(radios.addresses("127.0.0.1", "192.0.2.10", "tcp://127.0.0.1:5556")) == 3


def test_a_server_that_goes_away_does_not_end_the_playback_thread():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        address = f"tcp://127.0.0.1:{s.getsockname()[1]}"
    proc = subprocess.Popen([sys.executable, "-m", "pysdrlib", "server", "--bind", address, "--devices", "sim", "--open", "sim", "--no-shm"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ctrl = None
    try:
        for _ in range(100):
            try:
                with remote.Client(address, 1.0) as c:
                    if c.list():
                        break
            except Exception:
                time.sleep(0.1)
        else:
            pytest.skip("could not start a pysdrlib server")
        ctrl = Recorder(make(address, claim=True), nfft=256)
        ctrl.plots.add("PSD")
        ctrl.command("start")
        ctrl.start_stream()
        for _ in range(100):
            if ctrl.ticks:
                break
            time.sleep(0.05)
        assert ctrl.ticks
        stop(proc)
        for _ in range(400):
            if not ctrl.playing:
                break
            time.sleep(0.05)
        assert not ctrl.playing and ctrl.message.startswith("ERROR")
        time.sleep(0.5)
        assert ctrl.thread.is_alive() and ctrl.get_state()["message"].startswith("ERROR")
    finally:
        if ctrl is not None:
            ctrl.quit()
        stop(proc)
