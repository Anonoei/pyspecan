"""Two receive channels together: the merge of a high and a low gain spectrum, the cross spectrum, and the sink and plots on them"""
import numpy as np
import pytest

from pyspecan.measure import dual

pytest.importorskip("pysdrlib")

from pyspecan.config import Sink  # noqa: E402
from pyspecan.model.model import GetModel  # noqa: E402
from test_controller import Recorder  # noqa: E402


def test_the_merge_takes_the_low_gain_trace_over_its_floor():
    rng = np.random.default_rng(0)
    low = rng.normal(-80, 1, 512)
    high = low + 30 + rng.normal(0, 1, 512) # 30 dB more gain
    low[100] = -20.0 # a strong signal, the high gain channel compresses on it
    high[100] = -5.0
    low[300] = -50.0
    high[300] = -20.0 # -50 on the low one's scale
    m = dual.merge(high - 30, low) # the high gain trace on the low one's scale
    assert m.level[100] == -20.0 and m.from_low[100] and m.internal[100]
    assert m.from_low[300] and not m.internal[300]
    assert abs(float(np.median(m.level[:90])) - float(np.median(high[:90] - 30))) < 1e-9 # elsewhere the high gain one

def test_a_merge_of_two_sizes_is_refused():
    with pytest.raises(ValueError):
        dual.merge(np.zeros(4), np.zeros(5))

def test_the_cross_spectrum_averages_the_receivers_own_noise_away():
    rng = np.random.default_rng(1)
    n, frames = 1024, 400
    tone = 0.02 * np.exp(2j * np.pi * 0.125 * np.arange(n))
    cross = dual.Cross(frames)
    own = []
    for _ in range(frames):
        sig = tone * np.exp(1j * rng.uniform(0, 2 * np.pi))
        a = sig + 0.1 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        b = 1j * sig + 0.1 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        A, B = np.fft.fft(a)[None], np.fft.fft(b)[None]
        cross.add(A, B)
        own.append(abs(A[0]) ** 2)
    gain = 10 * np.log10(np.median(np.mean(own, axis=0)) / np.median(cross.power))
    assert gain == pytest.approx(5 * np.log10(frames), abs=2.0) # 13 dB lower than one channel's floor
    k = int(0.125 * n)
    assert cross.coherence[k] > 0.7 and np.median(cross.coherence) < 0.05
    assert cross.phase[k] == pytest.approx(-np.pi / 2, abs=0.1) # b is a turned by 90 degrees

def test_averaging_runs_after_n_frames():
    c = dual.Cross(2)
    one, two = np.ones((1, 8), complex), 3 * np.ones((1, 8), complex)
    c.add(one, one); c.add(two, two); c.add(two, two)
    assert c.count == 2
    assert c.sxx[0] == pytest.approx(9 * 0.5 + (1 + 9) / 2 * 0.5) # a running mean, each new frame weighs 1/2
    c.reset()
    assert c.sxy is None


# --- the sink and the plots, on a simulated radio with two channels --- #
def pair(**kw):
    model = GetModel(Sink.LIVE)(device="sim", arg=["channels=2"], nfft=256, **kw)
    model.sink.dev.configure(tone=50e3)
    return model

def test_a_pair_is_read_together_and_the_second_channel_is_a_sample_block_of_its_own():
    sink = pair(pair=1).sink
    try:
        assert sink.pair == 1 and sink.dev.rx_channels == (0, 1)
        sink.set_option("gain", "0.9")
        sink.set_option("gain_b", "0.1")
        sink.next(4096)
        a, b = sink.samples, sink.samples_b
        assert a is not None and b is not None and len(a) == len(b) == 4096
        assert sink.gain_offset_b is not None and sink.gain_offset_b > 0 # the first channel has the higher gain
        sink.set_option("pair", "off")
        sink.next(4096)
        assert sink.samples_b is None and sink.gain_offset_b is None
        with pytest.raises(ValueError, match="the one shown"):
            sink.set_pair(0)
    finally:
        sink.close()

def test_showing_the_pair_channel_drops_the_pair():
    sink = pair(pair=1).sink
    try:
        sink.set_option("channel", "1")
        assert sink.channel == 1 and sink.pair is None
    finally:
        sink.close()

def test_dual_gain_and_cross_spectrum_draw_with_two_channels_and_say_why_not_with_one():
    c = Recorder(pair(pair=1), nfft=256)
    try:
        c.set_radio("gain", "0.9")
        c.setting("radio:gain_b", "0.2")
        dg, cs = c.add_plot("Dual Gain"), c.add_plot("Cross Spectrum")
        for _ in range(4):
            c.step() if hasattr(c, "step") else c.tick()
        frames = c.ticks[-1][0]
        f = frames[dg]
        assert [t.name for t in f.axes[0].traces] == ["high gain", "low gain", "merged"]
        assert any(k == "Gain difference" for k, _ in f.readout)
        g = frames[cs]
        assert [t.name for ax in g.axes for t in ax.traces] == ["channel", "cross", "coherence", "phase"]
        coherence = g.axes[1].traces[0].y
        assert float(coherence.max()) > 0.9 # the sim's two channels carry the same tone
        c.setting("radio:pair", "off")
        c.step() if hasattr(c, "step") else c.tick()
        assert "off" in dict(c.ticks[-1][0][dg].readout)["Second channel"]
    finally:
        c.quit()

def test_redrawing_a_block_does_not_average_it_again():
    c = Recorder(pair(pair=1), nfft=256)
    try:
        cs = c.add_plot("Cross Spectrum")
        c.set_plot(cs, "avg", 100000)
        c.step()
        plot = c.plots.plots[cs]
        count = plot.cross.count
        for _ in range(5):
            plot.render() # a marker edit, a setting change: the same block
        assert plot.cross.count == count
        c.step()
        assert plot.cross.count > count
    finally:
        c.quit()

def test_a_pair_the_radio_refuses_leaves_the_stream_as_it_was():
    sink = pair().sink
    try:
        real = sink.dev.start_rx
        def refuse(channels=None, **kw):
            if channels is not None and len(channels) > 1:
                raise ValueError("cannot stream those together")
            return real(channels=channels, **kw)
        sink.dev.start_rx = refuse
        with pytest.raises(ValueError, match="together"):
            sink.set_pair(1)
        assert sink.pair is None and sink.channel == 0 and sink.dev.state["rx"]
        assert sink.next(2048) and sink.samples_b is None
    finally:
        sink.close()

def test_channel_and_pair_options_are_checked_at_the_start():
    with pytest.raises(ValueError, match="channel shown"):
        pair(channel=1, pair=1)
    with pytest.raises(ValueError, match="0-1"):
        pair(pair=5)

def test_a_radio_that_refuses_a_startup_option_is_not_left_open():
    with pytest.raises(ValueError, match="nope"):
        GetModel(Sink.LIVE)(device="sim", nfft=256, option=["set:nope=1"])

def test_a_saved_pair_and_its_gain_come_back_in_a_state():
    a = Recorder(pair(pair=1), nfft=256)
    try:
        a.setting("radio:gain_b", "0.3")
        text = a.save_state()
    finally:
        a.quit()
    b = Recorder(pair(), nfft=256)
    try:
        b.load_state(text)
        assert b.sink.pair == 1
        assert {o["key"]: o["value"] for o in b.sink.status()["options"]}["gain_b"] in ("0.28", "0.30", "0.29", "0.27", "0.31")
    finally:
        b.quit()

def test_a_state_with_a_persistence_plot_saves():
    c = Recorder(pair(), nfft=256)
    try:
        c.add_plot("Persistence")
        c.step()
        assert "Persistence" in c.save_state() # its drawing helper once hid the traces list a state reads
    finally:
        c.quit()

def test_a_sweep_runs_on_the_other_channel_while_the_one_shown_streams():
    model = pair()
    try:
        sink = model.sink
        sink.dev.caps.shared["freq"] = "channel" # the sim's channels share a tuner: say each has its own
        sink.set_option("gain", "0.4")
        cf = sink.dev.get_rx_freq(channel=0)
        assert sink.sweep_channel() == 1 and sink.next(4096)
        out = sink.sweep([cf - 5e6, cf + 5e6], 1024, aside=True)
        assert [f for f, _ in out] == [cf - 5e6, cf + 5e6] and set(sink.swept_cals) == {cf - 5e6, cf + 5e6}
        assert sink.dev.rx_channels == (0, 1) and sink.dev.get_rx_freq(channel=0) == cf
        assert sink.dev.get_rx_gain(channel=1) == pytest.approx(sink.dev.get_rx_gain(channel=0), abs=0.02)
        dropped = sink.dropped
        assert sink.next(4096) and len(sink.samples) == 4096 and sink.samples_b is None and sink.dropped == dropped
        sink.set_pair(1) # chosen to be shown: no longer only for sweeps
        assert sink.aside is None and sink.dev.rx_channels == (0, 1)
    finally:
        model.sink.close()
