"""What goes wrong around a radio: a server that goes away, another channel, another radio, two radios on one clock"""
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
