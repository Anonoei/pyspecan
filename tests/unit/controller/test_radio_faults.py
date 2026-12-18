"""What goes wrong around a radio: a server that goes away, another channel, another radio, two radios on one clock"""
import time

import pytest

pytest.importorskip("pysdrlib")

from pyspecan.config import Sink
from pyspecan.controller import setup
from pyspecan.model.model import GetModel
from test_controller import Recorder


def radio(**kw):
    return GetModel(Sink.LIVE)(device="sim", nfft=256, **kw)


def test_the_status_survives_a_radio_that_stops_answering(monkeypatch):
    sink = radio().sink
    try:
        had = sink.options()
        monkeypatch.setattr(sink.dev, "get_controls_revision", lambda: (_ for _ in ()).throw(TimeoutError("gone")))
        assert sink.status()["options"] == had
    finally:
        sink.close()


def test_another_channel_has_its_own_gain_reference():
    sink = radio(arg=["channels=2"]).sink
    try:
        sink.set_option("gain_mode", "track")
        sink.next(1000)
        sink.set_channel(1)
        assert sink._gain_ref is None
    finally:
        sink.close()


def test_a_radio_picked_later_without_the_channel_starts_on_the_first():
    sink = radio(channel=1, arg=["channels=2"]).sink
    try:
        sink.open_args = {}
        sink.set_device("sim")
        assert sink.ready() and sink.channel == 0
    finally:
        sink.close()


def test_two_radios_offer_no_channel_to_change():
    sink = radio(device_b="sim", Fs="1M", cf="100M", arg=[f"air=faults-{id(object())}", "channels=2"]).sink
    try:
        assert not {"channel", "pair"} & {o["key"] for o in sink.options()}
        with pytest.raises(ValueError, match="device-b"):
            sink.set_channel(1)
    finally:
        sink.close()


def test_segments_of_different_rbws_are_shown_as_mixed():
    c = Recorder(radio(), nfft=256)
    try:
        pid = c.plots.add("Sweep")
        c.plots.get(pid).set("segments", "90M-95M:10k;95M-100M:100k")
        assert {m["name"]: m["value"] for m in setup.measurement(c, pid)}["RBW"] == "mixed"
    finally:
        c.sink.close()


def test_a_long_sweep_takes_turns_while_stopped_and_frees_the_controller():
    """An EMI Scan of all a radio tunes is minutes: stopped or alone, it shows its progress and holds nothing else up"""
    ctrl = Recorder(radio(Fs="1M", cf="100M"))
    try:
        ctrl.start_stream()
        pid = ctrl.add_plot("Sweep")
        ctrl.set_plot(pid, "start", "90M")
        ctrl.set_plot(pid, "stop", "110M") # 25 steps, a few of these turns
        ctrl.plots.get(pid).TURN_ALONE = 0.3
        ctrl.command("next")
        progress, end = [], time.monotonic() + 60
        while time.monotonic() < end:
            with ctrl.lock: # free between the turns
                frame = ctrl.latest.get(pid)
                done = frame is not None and not ctrl.plots.unfinished()
                if frame is not None:
                    progress.append(dict(frame.readout).get("Progress"))
            if done:
                break
            time.sleep(0.01)
        assert not ctrl.playing and done and progress[-1] is None
        assert any(p is not None for p in progress), progress
        assert len(ctrl.plots.get(pid).last) > 1000
    finally:
        ctrl.quit()


def test_a_sweep_that_fails_part_way_says_so_and_is_not_swept_whole(monkeypatch):
    ctrl = Recorder(radio(Fs="1M", cf="100M"))
    try:
        ctrl.thread = None
        pid = ctrl.add_plot("Sweep")
        plot = ctrl.plots.get(pid)
        calls = []

        def lost(job, steps):
            calls.append(steps)
            raise RuntimeError("unplugged")
        monkeypatch.setattr(plot, "advance", lost)
        ctrl.source.can_sweep = lambda: True
        ctrl.source.continues = True
        ctrl.source.playing = False
        frame = plot.update()
        assert dict(frame.readout)["Sweep"] == "RuntimeError: unplugged"
        assert len(calls) == 1 and not plot.unfinished
    finally:
        ctrl.quit()


def test_the_status_says_the_gain_the_block_was_received_at():
    sink = radio(gain="20dB").sink
    try:
        sink.next(1000)
        assert sink.status()["gain_db"] == pytest.approx(sink.dev.get_rx_gain_db())
    finally:
        sink.close()
