"""What pyspecan takes from pysdrlib 0.5: file formats and SigMF, a live radio's RxMeta (lost and skipped samples),
recording, and sweeping. Live parts run against pysdrlib's simulated radio"""
import dataclasses
import time

import numpy as np
import pysdrlib
import pytest
from pysdrlib import FileSink, RxMeta

from pyspecan.config import Sink
from pyspecan.controller.base import Controller
from pyspecan.model.model import GetModel
from pyspecan.model.sink import live as live_mod
from pyspecan.model.sink import live_status as live_status_mod
from pyspecan.plots.sweep import plan


class Recorder(Controller):
    def __init__(self, model, **kwargs):
        super().__init__(model, None, **kwargs)
        self.ticks = []
    def deliver(self, frames, status):
        self.ticks.append((frames, status))

def tones(n=4096):
    t = np.arange(n)
    return (np.exp(2j*np.pi*0.1*t) + 0.25*np.exp(-2j*np.pi*0.3*t)).astype(np.complex64)

# --- files --- #
def test_the_format_comes_from_the_extension(tmp_path):
    x = tones()
    (x * 100).astype(np.complex64).view(np.float32).astype(np.int16).tofile(tmp_path / "c.cs16") # int16 I, Q
    sink = GetModel(Sink.FILE)(path=str(tmp_path / "c.cs16"), Fs="1M", nfft=256).sink
    assert sink.get_fmt().name == "ci16" and sink.max_samp == len(x) and not sink.note
    x.tofile(tmp_path / "c.cfile")
    sink.set_path(tmp_path / "c.cfile") # each file its own format
    assert sink.get_fmt().name == "cf32" and sink.max_samp == len(x)
    assert sink.next(len(x)) and np.allclose(sink.samples, x)

def test_a_name_that_says_nothing_is_read_as_cf32_and_says_so(tmp_path, capsys):
    tones().tofile(tmp_path / "capture.iq")
    c_kw = dict(Fs="1M", nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**c_kw), **c_kw)
    c.setting("path", str(tmp_path / "capture.iq"))
    assert c.sink.get_fmt().name == "cf32" and "cf32" in c.message and "capture.iq" in c.message
    assert "-F" in capsys.readouterr().out

def test_a_format_given_holds_for_every_file(tmp_path):
    tones().tofile(tmp_path / "a.cs16") # its name says ci16, it is really cf32
    sink = GetModel(Sink.FILE)(path=str(tmp_path / "a.cs16"), fmt="cf32", Fs="1M", nfft=256).sink
    assert sink.get_fmt().name == "cf32"
    sink.set_fmt("ci8")
    sink.set_path(tmp_path / "a.cs16")
    assert sink.get_fmt().name == "ci8"

def _sigmf(tmp_path, rate=2e6, freq=433.92e6):
    with FileSink(tmp_path / "rec.sigmf", rate=rate, freq=freq) as out:
        out.write(tones())
    return tmp_path / "rec.sigmf-meta"

def test_a_sigmf_recording_brings_its_rate_and_frequency(tmp_path):
    meta = _sigmf(tmp_path)
    sink = GetModel(Sink.FILE)(path=str(meta), nfft=256).sink
    assert sink.get_fs() == 2e6 and sink.get_cf() == 433.92e6 and sink.max_samp == 4096
    assert sink.next(4096) and np.allclose(sink.samples, tones())

def test_rate_and_frequency_given_at_launch_win_over_the_recording_then_the_next_file_brings_its_own(tmp_path):
    meta = _sigmf(tmp_path)
    sink = GetModel(Sink.FILE)(path=str(meta), Fs="1M", cf="100M", nfft=256).sink
    assert sink.get_fs() == 1e6 and sink.get_cf() == 100e6
    sink.set_path(meta) # opened later: the recording's
    assert sink.get_fs() == 2e6 and sink.get_cf() == 433.92e6

def test_seeking_clamps_to_the_file(tmp_path):
    tones().tofile(tmp_path / "c.cfile")
    sink = GetModel(Sink.FILE)(path=str(tmp_path / "c.cfile"), Fs="1M", nfft=256).sink
    sink.seek(10**9)
    assert sink.cur_samp == 4096 and not sink.next(1)
    sink.seek(-5)
    assert sink.cur_samp == 0 and sink.next(16)

# --- a live radio: what pysdrlib says about each block --- #
@pytest.fixture
def radio():
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256)
    yield m
    m.sink.close()

def scripted(sink, metas):
    """Make the radio's reads return blocks with these RxMeta, in turn"""
    it = iter(metas)
    def read(count, timeout=None, meta=False, latest=False, **kw):
        m = next(it)
        return np.ones(m.count, np.complex64), m
    sink.dev.read = read

def test_blocks_follow_each_other_unless_samples_were_lost_or_skipped(radio):
    sink = radio.sink
    m = lambda index, gaps=(), discarded=0: RxMeta(index=index, count=1000, freq=100e6, rate=1e6, gaps=gaps, discarded=discarded)
    scripted(sink, [m(0), m(1000), m(2000, gaps=((400, 50),)), m(3050), m(4057, gaps=((0, 7),)), m(5057),
                    m(9000, discarded=2943)])
    seen, where = [], []
    for _ in range(7):
        assert sink.next(1000)
        seen.append(sink.contiguous)
        where.append(sink.block_index)
    assert where == [0, 1000, 2000, 3050, 4057, 5057, 9000] # each block's place in the stream, lost samples counted
    # the first has nothing before it; a gap inside a block breaks it, the next follows it (the gap was inside it);
    # a gap at its start (already counted in its index) breaks a block, the next follows; samples skipped to show the newest break it too
    assert seen == [False, True, False, True, False, True, False]
    assert sink.dropped == 57 and sink.skipped == 2943
    live = sink.live_status()
    assert live["dropped"] == 57 and live["skipped"] == 2943 and live["recording"] is None

def test_a_break_skips_a_sequence_number_so_streams_start_over(radio):
    c = Recorder(radio, nfft=256)
    c.add_plot("PSD")
    m = lambda index: RxMeta(index=index, count=radio.get_block_size(), freq=100e6, rate=1e6)
    n = radio.get_block_size()
    scripted(radio.sink, [m(0), m(n), m(5 * n)])
    c.command("next"); c.command("next")
    seq = c.source.seq
    c.command("next") # 3n samples were lost
    assert c.source.seq == seq + 2
    assert all(not s.carry.size or s.seen == c.source.seq for s in c.source._streams.values())

def test_a_radio_that_is_gone_says_so(radio):
    def read(*a, **kw):
        raise pysdrlib.err.Lost("unplugged")
    radio.sink.dev.read = read
    with pytest.raises(ConnectionError, match="gone"):
        radio.sink.next(256)

def test_a_spectrum_mirrored_by_the_chain_is_turned_back_by_pysdrlib(radio):
    sink = radio.sink
    assert sink.dev.spectrum_inversion # pysdrlib's read conjugates where the chain mirrors (none on the sim: nothing done)
    assert not sink.inverted() and not sink.status()["inverted"]

def test_auto_is_the_first_antenna_and_the_default(radio, monkeypatch):
    sink = radio.sink
    ports = [{"port": "TX/RX", "antenna": "", "selected": False, "inverted": False, "label": "TX/RX"},
             {"port": "RX2", "antenna": "", "selected": True, "inverted": False, "label": "RX2"}]
    monkeypatch.setattr(live_status_mod, "radio_antennas", lambda dev, channel=0: [dict(a) for a in ports])
    picked = []
    monkeypatch.setattr(sink.dev, "set_rx_antenna", lambda name, channel=0: picked.append(name))
    first, *rest = sink.antennas()
    assert first["port"] == "auto" and first["selected"] and first["label"] == "auto (RX2)" and not any(a["selected"] for a in rest)
    sink.set_antenna("TX/RX")
    assert picked == ["TX/RX"] and not sink.antennas()[0]["selected"] and sink.antennas()[2]["selected"] # a port picked stays picked
    sink.set_option("antenna", "auto") # the control goes through the sink, which knows it is auto again
    assert picked[-1] == "auto" and sink.antennas()[0]["selected"]

def test_the_views_follow_an_antenna_port_switched_on_a_retune(radio):
    sink = radio.sink
    switched = pysdrlib.base.stream.Event(offset=0, kind="antenna", value="RX2")
    scripted(sink, [RxMeta(index=0, count=256, freq=100e6, rate=1e6), RxMeta(index=256, count=256, freq=100e6, rate=1e6, events=(switched,))])
    assert sink.next(256) and not sink.take_changed()
    assert sink.next(256) and sink.take_changed() and not sink.take_changed()

# --- recording --- #
def test_recording_keeps_every_sample_and_the_tuning(radio, tmp_path):
    c = Recorder(radio, nfft=256, record_dir=str(tmp_path))
    c.add_plot("PSD")
    path = c.start_record()
    assert c.playing and path.endswith(".sigmf-data") and str(tmp_path) in path and "100000000Hz" in path
    shown = 0
    for _ in range(20):
        c.step()
        shown += len(c.sink.samples)
        assert len(c.sink.samples) == radio.get_block_size()
    rec, written = c.sink.recording(), c.sink.recorder.count
    assert written >= shown and rec["seconds"] == round(written / 1e6, 3) # everything read, not just what was shown
    assert c.get_status()["radio_live"]["recording"]["path"] == path
    c.stop_record()
    assert "recorded" in c.message and c.sink.recording() is None
    f = pysdrlib.File(path)
    assert f.rate == 1e6 and f.freq == 100e6 and f.max_samp == written

def test_a_recording_keeps_what_came_before_the_radio_went(radio, tmp_path):
    sink = radio.sink
    sink.start_record(str(tmp_path / "last.cf32"))
    def read(count, **kw):
        e = pysdrlib.err.Lost("unplugged")
        e.samples = np.ones(300, np.complex64)
        e.meta = RxMeta(index=0, count=300, freq=100e6, rate=1e6)
        raise e
    sink.dev.read = read
    with pytest.raises(ConnectionError, match="gone"):
        sink.next(1000)
    assert sink.recorder.count == 300 # the partial read, written before saying the radio is gone

def test_a_path_with_a_format_records_that_format(radio, tmp_path):
    sink = radio.sink
    path = sink.start_record(tmp_path / "x.cs16")
    for _ in range(3):
        sink.next(256)
    n = sink.recorder.count
    sink.stop_record()
    assert path.endswith("x.cs16") and pysdrlib.File(path).max_samp == n and pysdrlib.File(path).fmt.name == "ci16"

def test_a_failing_recording_stops_and_says_why_without_stopping_the_display(radio, tmp_path):
    sink = radio.sink
    sink.start_record(tmp_path / "r.sigmf")
    def full(*a, **kw):
        raise OSError("No space left on device")
    sink.recorder.write = full
    assert sink.next(256) and len(sink.samples) == 256
    assert sink.recorder is None and "No space left" in sink.live_status()["record_error"]

def test_recording_needs_a_radio(tmp_path):
    tones().tofile(tmp_path / "c.cfile")
    kw = dict(path=str(tmp_path / "c.cfile"), Fs="1M", nfft=256)
    c = Recorder(GetModel(Sink.FILE)(**kw), **kw)
    with pytest.raises(ValueError, match="no radio"):
        c.command("record")

# --- a TCP IQ stream, in the sender's format --- #
@pytest.mark.parametrize("fmt, dtype, scale", [("ci16", np.int16, 32767), ("cu8", np.uint8, None), ("cf32", np.float32, 1)])
def test_tcpiq_reads_the_format_the_sender_sends(fmt, dtype, scale):
    import socket
    import threading
    x = (0.5 * tones(8192)).astype(np.complex64)
    iq = np.empty(2 * len(x), np.float64)
    iq[0::2], iq[1::2] = x.real, x.imag
    raw = (np.round(iq * 127.5 + 127.5) if scale is None else np.round(iq * scale) if dtype != np.float32 else iq).astype(dtype)
    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    def send():
        conn, _ = srv.accept()
        with conn:
            conn.sendall(raw.tobytes())
            time.sleep(1.0)
    threading.Thread(target=send, daemon=True).start()
    m = GetModel(Sink.TCPIQ)(tcp_host="127.0.0.1", tcp_port=port, tcp_fmt=fmt, Fs="1M", nfft=256)
    try:
        got = []
        while sum(map(len, got)) < 4096:
            assert m.sink.next(1024)
            got.append(m.sink.samples)
        y = np.concatenate(got)[:4096]
        y = y / np.abs(y).max() * np.abs(x[:4096]).max() # whatever full scale each format reads at
        assert np.allclose(y, x[:4096], atol=0.02), fmt
    finally:
        m.sink.close()
        srv.close()

def test_tcpiq_says_the_stream_is_gone_when_the_server_closes():
    import socket
    import threading
    srv = socket.create_server(("127.0.0.1", 0))
    def send():
        conn, _ = srv.accept()
        with conn:
            conn.sendall(np.zeros(2048, np.complex64).tobytes())
    threading.Thread(target=send, daemon=True).start()
    m = GetModel(Sink.TCPIQ)(tcp_host="127.0.0.1", tcp_port=srv.getsockname()[1], Fs="1M", nfft=256)
    try:
        with pytest.raises(ConnectionError, match="TCP IQ stream is gone"):
            for _ in range(10): # what arrived is read, then the closed stream says so
                m.sink.next(1024)
    finally:
        m.sink.close()
        srv.close()

def test_tcpiq_shows_the_rate_samples_arrive_at_and_uses_it_when_asked():
    import socket
    import threading
    rate, block = 200e3, 2000 # paced at 200 kS/s, declared as 1 MS/s
    srv = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()
    def send():
        conn, _ = srv.accept()
        with conn:
            chunk = (0.5 * tones(block)).tobytes()
            t0 = time.monotonic()
            for k in range(10**6):
                if stop.is_set():
                    break
                wait = t0 + k * block / rate - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                conn.sendall(chunk)
    threading.Thread(target=send, daemon=True).start()
    m = GetModel(Sink.TCPIQ)(tcp_host="127.0.0.1", tcp_port=srv.getsockname()[1], Fs="1M", nfft=256)
    c = Recorder(m, nfft=256)
    try:
        with pytest.raises(ValueError, match="no measured rate"):
            c.setting("fs", "measured") # nothing measured yet
        end = time.monotonic() + 6
        while time.monotonic() < end and not (m.sink.stream_status()["measured"] and time.monotonic() > end - 3):
            m.sink.next(1000)
        st = c.get_status()["stream"]
        assert st["peer"] and st["declared"] == 1e6 and st["mismatch"]
        assert st["measured"] == pytest.approx(rate, rel=0.05)
        assert m.get_fs() == 1e6 # shown, not applied
        c.setting("fs", "measured")
        assert m.get_fs() == pytest.approx(rate, rel=0.05) and m.get_fs() == float(f"{m.get_fs():.4g}")
        assert not c.get_status()["stream"]["mismatch"]
    finally:
        stop.set()
        m.sink.close()
        srv.close()

def test_the_file_format_option_points_tcpiq_to_its_own():
    from pyspecan.arguments import hint
    from pyspecan.config import View
    assert "--tcp_fmt" in hint("F", View.WEB, Sink.TCPIQ)

# --- sweeping --- #
def test_the_sweep_plan_tiles_the_span_on_one_grid():
    centers, keep = plan(88e6, 108e6, 1e6, 1024)
    df = 1e6 / 1024
    assert keep % 2 == 0 and keep <= 0.8 * 1024
    assert np.allclose(np.diff(centers)[:-1], keep * df) # each step starts where the last one's kept bins end
    assert centers[0] - keep * df / 2 == 88e6 and centers[-1] + keep * df / 2 >= 108e6
    assert 108e6 - df < centers[-1] <= 108e6 # the last step is not tuned beyond the span: it overlaps the one before
    centers, _ = plan(100e6, 100.1e6, 1e6, 1024) # narrower than half a step
    assert len(centers) == 1 and 100e6 < centers[0] <= 100.1e6
    with pytest.raises(ValueError):
        plan(108e6, 88e6, 1e6, 1024)

@pytest.fixture
def tone_radio(monkeypatch):
    """The sim radio hearing one carrier at 101.2 MHz, wherever it is tuned"""
    real = pysdrlib.open
    monkeypatch.setattr(live_mod.pysdrlib, "open", lambda name, **kw: real(
        name, tones=[{"freq": 101.2e6, "level": -10}], noise=-70, seed=1, **kw))
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=1024)
    yield m
    m.sink.close()

def test_the_sweep_finds_a_carrier_outside_the_tuned_span_and_tunes_back(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    assert "Sweep" in c.plot_types
    pid = c.add_plot("Sweep")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    c.set_plot(pid, "start", "98M")
    c.set_plot(pid, "stop", "104M")
    c.step()
    frame = c.latest[pid]
    plot = c.plots.get(pid)
    assert frame.axes[0].xmin == 98e6 and frame.axes[0].xmax == 104e6 and dict(frame.readout)["Steps"] == "8"
    freqs = plot.bin_freqs(len(plot.last))
    assert freqs[0] >= 98e6 and freqs[-1] <= 104e6 and np.allclose(np.diff(freqs), 1e6 / 1024)
    peak = freqs[np.argmax(plot.last)]
    assert abs(peak - 101.2e6) < 3e3 # outside 99.5-100.5 MHz, where the radio is tuned
    far = np.abs(freqs - 101.2e6) > 50e3
    assert plot.last[far].max() < plot.last.max() - 40 # and nowhere else: each step hears only what it covers
    assert tone_radio.sink.dev.get_rx_freq() == 100e6 and tone_radio.sink._next_index is None # tuned back, a break
    c.step() # and the next block is back at the center frequency
    assert c.sink.get_cf() == 100e6

def test_a_sweep_is_not_offered_for_a_file_and_says_why_without_control(tmp_path, tone_radio):
    tones().tofile(tmp_path / "c.cfile")
    kw = dict(path=str(tmp_path / "c.cfile"), Fs="1M", nfft=256)
    assert "Sweep" not in Recorder(GetModel(Sink.FILE)(**kw), **kw).plot_types
    c = Recorder(tone_radio, nfft=1024)
    pid = c.add_plot("Sweep")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    tone_radio.sink.start_record(tmp_path / "r.sigmf") # a sweep would retune the radio under the recording
    c.step()
    assert "recording" in dict(c.latest[pid].readout)["Sweep"]
    tone_radio.sink.stop_record()

def test_tcpiq_logs_where_it_listens_and_who_sends(caplog):
    import socket
    m = GetModel(Sink.TCPIQ)(tcp_listen=True, tcp_host="127.0.0.1", tcp_port=0, Fs="1M", nfft=256)
    try:
        st = m.sink.stream_status()
        port = int(st["address"].rsplit(":", 1)[1])
        assert st["listen"] and port > 0 and st["address"] == f"127.0.0.1:{port}"
        with caplog.at_level("INFO", logger="pyspecan"):
            with socket.create_connection(("127.0.0.1", port)) as conn:
                conn.sendall(np.zeros(4096, np.complex64).tobytes())
                end = time.monotonic() + 20
                while time.monotonic() < end and "connected" not in caplog.text:
                    time.sleep(0.05)
                me = f"{conn.getsockname()[0]}:{conn.getsockname()[1]}"
            end = time.monotonic() + 20
            while time.monotonic() < end and "dropped" not in caplog.text:
                time.sleep(0.05)
        assert f"sender {me} connected" in caplog.text and f"sender {me} dropped" in caplog.text
    finally:
        m.sink.close()

def test_tcpiq_says_where_in_its_log_line(caplog):
    with caplog.at_level("INFO", logger="pyspecan"):
        m = GetModel(Sink.TCPIQ)(tcp_listen=True, tcp_port=0, Fs="1M", nfft=256)
    try:
        assert f"listening on {m.sink.address} (every interface)" in caplog.text
        assert m.sink.address.startswith("0.0.0.0:") and not m.sink.address.endswith(":0")
    finally:
        m.sink.close()


def test_a_radio_can_be_chosen_by_label_with_arguments_of_its_own():
    m = GetModel(Sink.LIVE)(device="sim", label="sim", Fs="1M", cf="100M", nfft=256)
    try:
        assert m.sink.label == "sim" and m.sink.ready()
    finally:
        m.sink.close()
    with pytest.raises(ValueError, match="KEY=VALUE"):
        GetModel(Sink.LIVE)(device="sim", init=["oops"])

def test_segments_parse_and_say_what_is_wrong():
    from pyspecan.plots.sweep import Segment, parse_segments
    assert parse_segments("") == []
    assert parse_segments("30M-230M:cispr;230M-1G:120k:8;1G-2G") == [
        Segment(30e6, 230e6, None, "C/D"), Segment(230e6, 1e9, 120e3, None, 8), Segment(1e9, 2e9)]
    assert parse_segments("1G-2G:1M")[0].rbw == 1e6 # M is mega whatever the case of the rest
    assert parse_segments("9k-150k:cispr-a")[0].band == "A" and parse_segments("1G-2G:cispr")[0].band == "E"
    for bad in ("30M", "230M-30M", "1G-2G;1.5G-3G", "1M-2M:0", "1M-2M:auto:x", "1M-2M:a:b:c", "1M-2M:cispr-z"):
        with pytest.raises(ValueError):
            parse_segments(bad)

def test_a_segmented_sweep_measures_each_range_with_its_own_resolution(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    pid = c.add_plot("Sweep")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    c.set_plot(pid, "segments", "98M-99M:2k:2;101M-102M:8k:2")
    c.step()
    plot = c.plots.get(pid)
    frame = c.latest[pid]
    freqs, widths = plot.bin_freqs(len(plot.last)), plot._widths
    assert freqs[0] >= 98e6 and freqs[-1] <= 102e6 and not ((freqs > 99.05e6) & (freqs < 100.95e6)).any() # the gap is not measured
    assert len(widths) == len(freqs) and widths.min() < widths.max()
    assert frame.axes[0].xmin == 98e6 and frame.axes[0].xmax == 102e6
    assert dict(frame.readout)["RBW"].count("/") == 1 # two resolution bandwidths
    peak = freqs[np.argmax(plot.last)]
    assert abs(peak - 101.2e6) < 10e3
    # a marker works on the uneven grid: the peak is found where the carrier is, and its band power is a sum over the bins' own widths
    plot.markers.add("peak", rank=1)
    plot.markers.add("channel", freq="101.2M", bw="200k")
    c.step()
    values = plot.marker_values
    assert abs(values["M1 freq"][0] - 101.2e6) < 10e3
    assert values["M2 power"][0] == pytest.approx(-10.0, abs=0.5) # the carrier's power: the sum over each bin's own width
    with pytest.raises(ValueError, match="different RBWs"):
        plot.bin_rbw()
    c.set_plot(pid, "unit", "dBm/Hz")
    c.step() # in a density the levels need no one RBW
    assert len(plot.last) == len(plot._widths)

def test_an_emi_scan_sweeps_cispr_bands_and_measures_its_peaks_with_detectors(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    assert "EMI Scan" in c.plot_types
    pid = c.add_plot("EMI Scan")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    for key, value in (("segments", "98M-103M:cispr-cd"), ("unit", "dBuV"), ("dwell", "100"), ("peaks", 2),
                       ("limit", "CISPR 32 B conducted QP"), ("margin", -6.0)):
        c.set_plot(pid, key, value)
    c.step()
    plot = c.plots.get(pid)
    frame = c.latest[pid]
    assert dict(frame.readout)["RBW"] == "120 kHz" and any(t.name == "limit" for t in frame.axes[0].traces)
    plot.act("final")
    assert plot.finals and abs(plot.finals[0]["freq"] - 101.2e6) < 130e3
    r = plot.finals[0]
    assert r["peak"] >= r["quasi-peak"] - 0.5 and r["quasi-peak"] >= r["average"] - 0.5 # a steady carrier: the three agree
    assert r["peak"] == pytest.approx(plot.last.max(), abs=3.0)
    c.step()
    frame = c.latest[pid]
    assert any("PK" in v and "QP" in v and "AV" in v for _, v in frame.readout)
    assert frame.table is not None and frame.table.columns[0] == "Frequency" and len(frame.table.rows) == len(plot.finals)
    assert all(r["margin"] == pytest.approx(r["limit"] - r["quasi-peak"]) for r in plot.finals) # the limit's detector is the quasi-peak
    plot.act("clear final")
    assert plot.finals == []
    plot.reset()
    with pytest.raises(ValueError, match="sweep first"):
        plot.act("final")

def test_an_unwatched_local_radio_stops_streaming_and_starts_again(tone_radio):
    class Unwatched(Recorder):
        watched = False
        def can_stream(self):
            return self.watched
    c = Unwatched(tone_radio, nfft=1024, idle_release=1)
    c.idle_after = 0.0
    c.playing = True
    assert c.tick() and tone_radio.sink.dev.state["rx"]
    c.watch_idle(); c.watch_idle()
    assert c.idled and not tone_radio.sink.dev.state["rx"] # open, not streaming
    c.watched = True
    c.watch_idle()
    assert not c.idled and tone_radio.sink.dev.state["rx"] and not c.message
    assert c.tick() # blocks again

# --- the radio's limits (the sim tunes 1 Hz to 10 GHz) --- #
def test_a_frequency_the_radio_cannot_tune_is_refused_and_nothing_moves(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    with pytest.raises(pysdrlib.err.InvalidValue):
        c.setting("cf", "20G")
    assert c.sink.get_cf() == 100e6
    with pytest.raises(ValueError, match="--cf"):
        GetModel(Sink.LIVE)(device="sim", cf="20G", nfft=1024)

def test_a_radio_chosen_later_that_cannot_reach_the_frequency_keeps_its_own(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    c.sink.adopt(cf=20e9) # as if the radio before this one went there
    c.setting("device", "sim")
    assert c.sink.get_cf() < 10e9 and "keeps its own center frequency" in c.message

def test_a_sweep_stops_where_the_radio_does(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    c.setting("cf", "9999M")
    pid = c.add_plot("Sweep")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    c.step()
    plot = c.plots.get(pid)
    assert plot.span() == (9999e6 - 2.5e6, 10e9) # blank ends
    freqs = plot.bin_freqs(len(plot.last))
    assert freqs[-1] <= 10e9 and np.allclose(np.diff(freqs), 1e6 / 1024) # the overlapping last step joins on the grid

def test_a_gain_the_radio_changed_by_itself_is_followed(radio):
    import dataclasses
    from types import SimpleNamespace
    sink = radio.sink
    real = sink.dev.read
    def read(*a, **kw):
        x, meta = real(*a, **kw)
        return x, dataclasses.replace(meta, events=(SimpleNamespace(kind="gain"),))
    sink.status() # the controls are cached
    sink.dev.set_rx_gain(0.25)
    sink.dev.read = read
    assert sink.next(1024)
    assert sink.take_changed() and not sink.take_changed()
    assert sink.get_rx() == pytest.approx(0.25, abs=0.05)
    assert float(next(o for o in sink.status()["options"] if o["key"] == "gain")["value"]) == pytest.approx(0.25, abs=0.05)

def test_a_retune_asks_the_radio_for_its_gain_again(radio):
    sink = radio.sink
    sink.status()
    sink.dev.set_rx_gain(0.25)
    radio.set_cf("150M")
    assert sink.get_rx() == pytest.approx(0.25, abs=0.05) and sink._opts is None

def test_a_sweep_says_which_steps_clipped(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    pid = c.add_plot("Sweep")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    c.set_plot(pid, "start", "98M")
    c.set_plot(pid, "stop", "104M")
    c.step()
    assert "Clipping" not in dict(c.latest[pid].readout)
    tone_radio.sink.dev.tones = [{"freq": 101.2e6, "level": 3}] # over full scale: the steps that hear it clip
    c.step()
    assert "lower the gain" in dict(c.latest[pid].readout)["Clipping"]
    for offset in (0.0, 250e3): # also with the samples shifted back
        tone_radio.sink.sweep([101.1e6], 4096, offset) # not on the carrier: DC correction would remove it
        assert tone_radio.sink.swept_clipped
        tone_radio.sink.sweep([99e6], 4096, offset)
        assert not tone_radio.sink.swept_clipped

# --- 0.9.0 regressions --- #
def test_a_rate_change_keeps_the_center_panned_to(monkeypatch):
    sim = pytest.importorskip("pysdrlib.sim.sim")
    from pysdrlib.base.caps import Range
    caps = sim.Sim.caps.fget
    # a radio that makes low rates with its DDC, which is what a pan moves
    monkeypatch.setattr(sim.Sim, "caps", property(lambda self: dataclasses.replace(caps(self), rates=[Range(2e6, 20e6)])))
    sink = GetModel(Sink.LIVE)(device="sim", Fs="250k", cf="100M", nfft=256).sink
    try:
        sink.set_cf(100.6e6)
        assert sink.dev.get_rx_offset() == pytest.approx(600e3) # panned, not retuned
        sink.set_fs(1e6) # the DDC reaches less far at this rate
        assert sink.get_cf() == pytest.approx(100.6e6) and sink.dev.get_rx_freq() == pytest.approx(100.6e6)
    finally:
        sink.close()

def test_a_pan_lets_auto_pick_the_antenna_again(radio, monkeypatch):
    sink, picked = radio.sink, []
    offset = [0.0]
    monkeypatch.setattr(sink.dev, "get_rx_offset_range", lambda channel=0: (-1e6, 1e6))
    monkeypatch.setattr(sink.dev, "get_rx_offset", lambda channel=0: offset[0])
    monkeypatch.setattr(sink.dev, "set_rx_offset", lambda hz, channel=0, flush=False: offset.__setitem__(0, hz))
    monkeypatch.setattr(sink.dev, "rx_antennas", lambda channel=0: ["A", "B"])
    monkeypatch.setattr(sink.dev, "set_rx_antenna", lambda name, channel=0: picked.append(name))
    sink.set_cf(100.2e6)
    assert picked == ["auto"]
    sink.antenna_auto = False # a port chosen stays
    sink.set_cf(100.3e6)
    assert picked == ["auto"]

def test_another_radio_starts_on_antenna_auto(radio):
    radio.sink.antenna_auto = False
    radio.sink.set_device("sim")
    assert radio.sink.antenna_auto

def test_a_watched_radio_somebody_else_took_is_still_closed(radio, monkeypatch):
    sink, closed = radio.sink, []
    class Taken:
        is_controller = False
        state = {"rx": False}
        def claim(self):
            raise pysdrlib.err.Busy("somebody has it")
        def close(self):
            closed.append(True)
    sink.dev.close()
    monkeypatch.setattr(sink, "dev", Taken())
    monkeypatch.setattr(sink, "remote", True)
    monkeypatch.setattr(sink, "hosted", False)
    sink.close()
    assert closed == [True]

def test_gapless_reads_what_queued_up_and_shows_all_of_it():
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256, gapless=True)
    try:
        sink = m.sink
        seen = []
        def read(count, timeout=None, meta=False, latest=False, **kw):
            seen.append((count, latest))
            return np.ones(count, np.complex64), RxMeta(index=sum(c for c, _ in seen[:-1]), count=count, freq=100e6, rate=1e6)
        sink.dev.read = read
        sink.dev.wait_available = lambda *a, **k: 100_000
        assert sink.next(1000)
        assert seen[0][0] == 100_000 and seen[0][1] is False and len(sink.samples) == 100_000 and sink.skipped == 0
        sink.dev.wait_available = lambda *a, **k: 10_000_000
        assert sink.next(1000) and seen[1][0] == int(sink.GAPLESS_READ_S * 1e6) # capped: the rest waits for the next read
        assert sink.contiguous and sink.live_status()["gapless"] is True
    finally:
        m.sink.close()

def test_not_gapless_reads_the_newest(radio):
    sink = radio.sink
    got = []
    def read(count, timeout=None, meta=False, latest=False, **kw):
        got.append(latest)
        return np.ones(count, np.complex64), RxMeta(index=0, count=count, freq=100e6, rate=1e6)
    sink.dev.read = read
    assert sink.next(1000) and got == [True] and not sink.gapless

class _TxDev:
    """What `stimulate` calls on a radio that transmits, recorded"""
    def __init__(self, timed):
        from types import SimpleNamespace
        self.caps = SimpleNamespace(channels={"rx": 1, "tx": 1}, timed_tx=timed, timed_start=timed)
        self.state = {"rx": True, "tx": False}
        self.calls = []
        self.is_controller = True
        self.quality = "quiet"
    def close(self):
        pass
    def get_tx_quality(self):
        return self.quality
    def set_tx_quality(self, quality):
        self.calls.append(("set_tx_quality", quality)); self.quality = quality
    def get_tx_sample_rate(self, ch=0):
        return 1e6
    def get_time(self):
        return 10.0
    def stop_rx(self):
        self.calls.append("stop_rx"); self.state["rx"] = False
    def start_rx(self, at=None, channels=None):
        self.calls.append(("start_rx", at)); self.state["rx"] = True
    def start_tx(self, at=None):
        self.calls.append(("start_tx", at)); self.state["tx"] = True
    def write(self, x, timeout=None):
        self.calls.append(("write", len(x)))
    def stop_tx(self, drain=False):
        self.calls.append(("stop_tx", drain)); self.state["tx"] = False
    def read(self, count, timeout=None, meta=False, channel=None, **kw):
        self.calls.append(("read", count))
        return np.zeros(count, np.complex64), RxMeta(index=0, count=count, freq=100e6, rate=1e6)

@pytest.mark.parametrize("timed", [True, False])
def test_stimulate_transmits_once_and_restarts_the_receive_stream(radio, timed):
    sink = radio.sink
    sink.dev = _TxDev(timed)
    with pytest.raises(ValueError, match="--allow-tx"):
        sink.stimulate(np.ones(1000, np.complex64))
    sink.allow_tx = True
    assert sink.can_transmit()
    x, meta = sink.stimulate(np.ones(1000, np.complex64))
    calls = sink.dev.calls
    assert len(x) == meta.count > 1000 and sink.dev.state == {"rx": True, "tx": False}
    assert calls[0] == "stop_rx" and calls[-1][0] == "start_rx" and ("write", 1000) in calls and ("stop_tx", True) in calls
    starts = [c for c in calls if c[0] in ("start_rx", "start_tx")]
    if timed: # both at times of the radio's clock, the transmit after the receive
        assert [c[0] for c in starts[:2]] == ["start_rx", "start_tx"] and starts[0][1] is not None and starts[1][1] > starts[0][1]
    else:
        assert all(c[1] is None for c in starts)
    assert sink._next_index is None

def test_a_clean_stimulus_asks_the_radio_to_calibrate_its_transmitter_first(radio):
    sink = radio.sink
    sink.dev, sink.allow_tx = _TxDev(True), True
    sink.stimulate(np.ones(100, np.complex64))
    assert ("set_tx_quality", "clean") not in sink.dev.calls and sink.dev.quality == "quiet"
    sink.dev.calls.clear()
    sink.stimulate(np.ones(100, np.complex64), clean=True)
    calls = sink.dev.calls
    assert sink.dev.quality == "clean" and calls.index(("set_tx_quality", "clean")) < [c[0] if isinstance(c, tuple) else c for c in calls].index("start_tx")
    sink.stimulate(np.ones(100, np.complex64))
    assert sink.dev.quality == "quiet"

def test_a_rate_the_radio_cannot_keep_up_with_is_warned_of(radio, caplog):
    sink = radio.sink
    assert sink.max_rate() == sink.dev.caps.max_rate(1) and not sink.rate_warning()
    sink.dev.caps.reliable_rate = 500e3 # (what an RTL-SDR declares: it loses samples above)
    assert sink.max_rate() == 500e3 and "expect lost samples" in sink.rate_warning()
    assert sink.live_status()["rate_warning"] == sink.rate_warning()
    with caplog.at_level("WARNING"):
        sink.set_fs(400e3)
        assert not sink.rate_warning() and not caplog.records
        sink.set_fs(1e6)
    assert "expect lost samples" in caplog.text

def test_the_radios_own_account_of_itself_is_in_its_status(radio):
    status = radio.sink.status()
    assert status["hardware"]["rx_freq"] == 100e6 and "reference locked" in status["hardware_text"]
    assert status["max_rate"] == radio.sink.dev.caps.max_rate(1)

def test_an_internal_clock_is_not_called_unlocked():
    from pyspecan.model.sink.live_status import hardware_text
    assert hardware_text({"clock_source": "internal", "ref_locked": False, "lo_locked": True, "temperature": 38.2}) == "clock internal · LO locked · 38 °C"
    assert "reference NOT LOCKED" in hardware_text({"clock_source": "external", "ref_locked": False})

def test_tracking_headroom_is_kept_across_gain_modes(radio):
    sink = radio.sink
    assert any(o["key"] == "headroom_db" for o in sink.options())
    sink.set_option("headroom_db", "3")
    assert sink._headroom == 3.0
    sink.set_option("gain_mode", "track")
    assert sink.dev.get_rx_gain_mode(0) == "track" and sink.dev._trackers[0].headroom_db == 3.0
    sink.set_option("headroom_db", "")
    assert sink._headroom is None and sink.dev._trackers[0].headroom_db is None

def test_the_network_plot_through_a_simulated_radio_on_the_air():
    """pysdrlib's air: the sim transmits into it and hears itself, so the whole path (stimulus, capture, alignment, transfer)
    runs, and the air's link is the device between: its loss is the gain read back. (Untimed on the wall clock the delay moves by
    milliseconds from one shot to the next, so a delay or a reflection against calibration is not tested here: timed transmit is)"""
    from pyspecan.plots import PLOTS, Source
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256, allow_tx=True, arg=[f"air=pyspecan-test-{id(object())}", "transmit=true"])
    try:
        air = m.sink.dev.air
        src = Source(m)
        assert src.can_transmit()
        p = PLOTS.get("Network")(src, transmit=True, duration=4.0, tail=300.0) # the sim hears the air 100 ms late
        gains = []
        for loss in (0.0, 6.0206):
            air.loss_db = loss
            frame = p.update()
            r = dict(frame.readout)
            assert "Gain" in r, r
            assert float(r["Coherence"].split()[0]) > 0.9
            gains.append(float(r["Gain"].split()[0]))
        assert gains[0] - gains[1] == pytest.approx(6.02, abs=0.3)
        frame.to_dict()
    finally:
        m.sink.close()

def _timed_sim(name):
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256, allow_tx=True, arg=[f"air={name}-{id(object())}", "transmit=true"])
    if not m.sink.dev.caps.timed_tx:
        m.sink.close()
        pytest.skip("this pysdrlib's sim can't transmit at a time (it needs its timed transmit on an air)")
    return m

def test_a_timed_stimulus_comes_back_after_the_same_delay_every_time():
    from pyspecan.measure import network
    m = _timed_sim("timed")
    try:
        sink, burst = m.sink, network.chirp(4096, -4e5, 4e5, 1e6) * np.float32(0.1)
        lags = []
        for delay in (0.0, 0.0, 20e-6, 20e-6):
            sink.dev.air.delay = delay
            x, _ = sink.stimulate(burst, 0.2)
            lags.append(network.delay(burst, x, 1e6)[0])
        assert lags[0] == pytest.approx(lags[1], abs=1e-9) and lags[2] == pytest.approx(lags[3], abs=1e-9)
        assert lags[2] - lags[0] == pytest.approx(20e-6, abs=1e-6) # the air's delay, to a fraction of a sample
    finally:
        m.sink.close()

def test_a_reflection_is_found_at_its_distance_through_a_simulated_air():
    """Short, open and load are the air's phase and loss; the device is a loss and a further delay: a TDR on the simulated link"""
    from pyspecan.plots import PLOTS, Source
    m = _timed_sim("tdr")
    try:
        air, src = m.sink.dev.air, Source(m)
        vf, extra = 0.66, 4e-6
        p = PLOTS.get("Network")(src, transmit=True, duration=4.0, tail=250.0, mode="S11 reflection", vf=vf)
        for std, phase, loss in (("short", np.pi, 0.0), ("open", 0.0, 0.0), ("load", 0.0, 120.0)):
            air.phase, air.loss_db, air.delay = phase, loss, 0.0
            p.set("standard", std)
            p.update()
        air.phase, air.loss_db, air.delay = 0.0, 20 * np.log10(1 / 0.3), extra
        p.set("standard", "measure")
        r = dict(p.update().readout)
        assert r["Calibration"] == "short, open and load"
        magnitude, where = r["Reflection 1"].split(" at ")
        assert float(magnitude) == pytest.approx(0.3, abs=0.05)
        assert float(where.split()[0]) == pytest.approx(vf * 299_792_458.0 * extra / 2, abs=15)
    finally:
        m.sink.close()

def test_the_loopback_tests_through_a_simulated_air():
    from pyspecan.plots import PLOTS, Source
    m = _timed_sim("loop")
    try:
        air, src = m.sink.dev.air, Source(m)
        air.loss_db = 6.0206
        p = PLOTS.get("Loopback")(src, transmit=True, tail=250.0, steps=7)
        assert "press Run" in dict(p.update().readout)["Loopback"]
        p.act("run")
        r = dict(p.update().readout)
        assert float(r["Gain"].split()[0]) == pytest.approx(-6.02, abs=0.5) and float(r["Flatness"].split()[0]) < 1.0
        p.set("test", "linearity"); p.set("amplitude", 0.5); p.set("range", 20.0)
        p.act("run")
        frame = p.update()
        r = dict(frame.readout)
        assert float(r["Small signal gain"].split()[0]) == pytest.approx(-6.02, abs=0.5)
        assert len(frame.axes) == 2 and "not reached" in r["1 dB compression"] # a linear sim does not compress
        p.set("test", "image")
        p.act("run")
        r = dict(p.update().readout)
        assert "Image" in r and float(r["LO leakage"].split()[0]) < -20
        frame.to_dict()
    finally:
        m.sink.close()

def test_the_loopback_run_needs_transmit_on(radio):
    from pyspecan.plots import PLOTS, Source
    p = PLOTS.get("Loopback")(Source(radio))
    with pytest.raises(ValueError, match="transmit"):
        p.act("run")

def test_network_single_capture_holds_the_capture_and_gates_and_marks_the_reflection():
    from pyspecan.plots import PLOTS, Source
    m = _timed_sim("hold")
    try:
        air, src = m.sink.dev.air, Source(m)
        vf, extra = 0.66, 4e-6
        p = PLOTS.get("Network")(src, transmit=True, duration=4.0, tail=250.0, mode="S11 reflection", vf=vf, continuous=False)
        assert "press Capture" in dict(p.update().readout)["Network"]
        for std, phase, loss in (("short", np.pi, 0.0), ("open", 0.0, 0.0), ("load", 0.0, 120.0)):
            air.phase, air.loss_db, air.delay = phase, loss, 0.0
            p.set("standard", std)
            p.act("capture")
            p.update()
        air.phase, air.loss_db, air.delay = 0.0, 20 * np.log10(1 / 0.3), extra
        p.set("standard", "measure")
        p.act("capture")
        frame = p.update()
        r = dict(frame.readout)
        assert r["Calibration"] == "short, open and load" and frame.axes[0].markers[0].label == "1"
        air.loss_db = 40.0 # held: another update does not transmit again
        again = dict(p.update().readout)
        assert again["Reflection 1"] == r["Reflection 1"]
        d = float(r["Reflection 1"].split(" at ")[1].split()[0])
        p.set("gate_start", d + 100.0); p.set("gate_stop", d + 200.0) # a gate away from the reflection
        gated = p.update()
        assert "Gate" in dict(gated.readout) and gated.axes[0].bands
        p.set("mode", "S11 Smith chart")
        smith = p.update()
        assert [mk.label for mk in smith.axes[0].markers] == ["start", "mid", "end"]
    finally:
        m.sink.close()

def test_two_simulated_radios_start_together_and_feed_the_cross_plots():
    from pyspecan.plots import Source
    m = GetModel(Sink.LIVE)(device="sim", device_b="sim", Fs="1M", cf="100M", nfft=256, arg=[f"air=pyspecan-pair-{id(object())}"])
    try:
        sink = m.sink
        if sink.group is None:
            pytest.skip("this pysdrlib has no RxGroup")
        assert sink.group.start_time is not None and sink.dev_b is not sink.dev
        src = Source(m)
        for _ in range(3):
            assert sink.next(4096)
        a, b = np.asarray(sink.samples), np.asarray(sink.samples_b)
        assert len(a) == len(b) == 4096 and src.paired and not sink.note
        sink.set_cf(101e6) # both follow: the stream starts again together, and goes on
        assert sink.next(4096) and len(sink.samples_b) == 4096 and sink.group.start_time is not None
        assert abs(sink.dev_b.get_rx_freq(channel=0) - sink.dev.get_rx_freq(channel=0)) < 1
    finally:
        m.sink.close()
    assert m.sink.dev_b is None and m.sink.group is None

def test_device_b_takes_channel_zero_only():
    with pytest.raises(ValueError, match="device-b"):
        GetModel(Sink.LIVE)(device="sim", device_b="sim", pair=1, Fs="1M", cf="100M", nfft=256)

def test_phase_noise_cross_takes_two_radios():
    from pyspecan.plots import PLOTS, Source
    m = GetModel(Sink.LIVE)(device="sim", device_b="sim", Fs="1M", cf="100M", nfft=256, arg=[f"air=pyspecan-pn-{id(object())}"])
    try:
        src = Source(m)
        assert m.sink.next(16384)
        p = PLOTS.get("Phase Noise")(src, method="cross")
        assert "needs" not in str(dict(p.update().readout).get("Cross", ""))
    finally:
        m.sink.close()

def test_the_sink_hears_the_radios_events_instead_of_asking(monkeypatch):
    from pysdrlib.base import settings as psettings
    monkeypatch.setattr(psettings.events, "LOCK_CHECK", 0.0)
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256)
    sink = m.sink
    try:
        assert sink.next(4096) and sink._listening == [sink.dev]
        sink.dev.overload(0.5)
        assert sink.next(4096) and sink.overloads == 1
        sink.dev.set_locked(ref=False)
        sink.next(4096), sink.next(4096)
        assert "ref" in sink.live_status()["unlocked"] and "lost its lock" in sink.note
        sink.dev.set_locked(ref=True)
        sink.next(4096), sink.next(4096)
        st = sink.live_status()
        assert st["unlocked"] == "" and sink.note == "" and st["overloads"] == 1
        assert {e["kind"] for e in st["events"]} >= {"unlocked", "locked"}
    finally:
        sink.close()
    assert sink._listening == []

def test_servers_that_announce_themselves_reach_the_radio_list_without_asking(monkeypatch):
    import pyspecan.model.sink.live as live
    import pyspecan.model.sink.live_status as live_status
    seen = {}
    def fake_browse(on_change):
        seen["notify"] = on_change
        return type("B", (), {"close": lambda self: seen.setdefault("closed", True)})()
    monkeypatch.setattr(live, "browse", fake_browse)
    m = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256, browse=True)
    sink = m.sink
    try:
        before = sink.live_status()["servers"]
        seen["notify"](["tcp://10.0.0.5:5555"]) # a server announced itself
        assert sink.advertised == ["tcp://10.0.0.5:5555"] and sink.live_status()["servers"] == before + 1
        monkeypatch.setattr(live_status, "radio_choices", lambda servers, here, local: [{"label": s, "target": s} for s in servers])
        assert any("10.0.0.5" in r["label"] for r in sink.radios())
    finally:
        sink.close()
        sink._stop_browse()
    assert seen["closed"]

def test_the_console_says_when_the_servers_changed_until_radios_lists_them(radio):
    c = Recorder(radio, nfft=256)
    sink = c.sink
    assert "servers changed" not in " ".join(c.console_parts()) # what there was at the start is not news
    sink._advertised(["tcp://10.0.0.7:5555"])
    assert "servers changed" in " ".join(c.console_parts())
    from pyspecan.controller.CUI.source_commands import SourceCommands
    SourceCommands.cmd_radios(c, []) # the console's own command
    assert "servers changed" not in " ".join(c.console_parts())


def test_the_sweep_spectrogram_stacks_sweeps_into_a_waterfall(tone_radio):
    c = Recorder(tone_radio, nfft=1024)
    assert "Sweep Spectrogram" in c.plot_types
    pid = c.add_plot("Sweep Spectrogram")
    c.set_plot(pid, "steps", 64); c.set_plot(pid, "alternate", False)  # the whole sweep on a block, whatever else is shown
    c.set_plot(pid, "start", "98M")
    c.set_plot(pid, "stop", "104M")
    c.set_plot(pid, "cols", 600)
    c.step()
    c.step()
    frame = c.latest[pid]
    ax = frame.axes[0]
    assert ax.xmin == 98e6 and ax.xmax == 104e6 and ax.image is not None and ax.image.scroll
    assert ax.image.data.shape == (1, 600) and not ax.image.clear and dict(frame.readout)["Steps"] == "8"
    plot = c.plots.get(pid)
    assert len(plot._rows) == 2 and plot._dt and plot._dt > 0 # a row a sweep, timed on the clock
    peak = 98e6 + (np.argmax(np.asarray(plot._rows[-1], dtype=float)) + 0.5) * 6e6 / 600
    assert abs(peak - 101.2e6) < 15e3 # the carrier outside the tuned span
    assert tone_radio.sink.dev.get_rx_freq() == 100e6 # tuned back
    frame.to_dict()
    # a redraw of the same block sweeps no more and adds no row
    c.latest.pop(pid, None)
    plot.render()
    assert len(plot._rows) == 2
    c.set_plot(pid, "segments", "98M-99M:2k:2;101M-102M:8k:2")
    c.step()
    row = np.asarray(plot._rows[-1], dtype=float)
    cols = len(row)
    mid = row[int(cols * 0.40):int(cols * 0.60)] # 99.6 to 100.4 MHz: the gap between the segments
    assert mid.max() == pytest.approx(mid.min()) and row.max() > mid.max() + 20 # the floor, under the carrier
    plot.set("cols", 600)

def test_the_sweep_spectrogram_says_why_it_cannot_sweep(tmp_path):
    from conftest import FakeModel  # a source that is not a radio
    from pyspecan.plots import PLOTS
    from pyspecan.plots.source import Source
    src = Source(FakeModel(fs=1e6, nfft=1024))
    p = PLOTS.get("Sweep Spectrogram")(src, start="1M", stop="2M")
    src.model.samples = np.zeros(4096, np.complex64)
    src.tick()
    f = p.update()
    assert f is not None and "radio" in dict(f.readout)["Sweep"]

def test_radios_that_lose_their_common_start_are_read_again(monkeypatch):
    m = GetModel(Sink.LIVE)(device="sim", device_b="sim", Fs="1M", cf="100M", nfft=256, arg=[f"air=pyspecan-regroup-{id(object())}"])
    try:
        sink = m.sink
        real, lost = sink.group.read, [True]
        def read(*a, **k):
            got = real(*a, **k)
            return dataclasses.replace(got, ok=False) if lost and lost.pop() else got
        monkeypatch.setattr(sink.group, "read", read)
        assert sink.next(4096) and not lost and len(sink.samples) == 4096 # not False, which ends playback
    finally:
        m.sink.close()

def test_a_long_block_shows_its_front_as_it_is_read():
    model = GetModel(Sink.LIVE)(device="sim", Fs="1M", cf="100M", nfft=256)
    sink = model.sink
    seen = []
    try:
        assert sink.next(500_000, lambda x, share: seen.append((x, x.copy(), share)))
        assert [round(share, 1) for _, _, share in seen] == [0.2, 0.4, 0.6, 0.8] and len(sink.samples) == 500_000
        for x, then, share in seen: # each preview the front of the one block, not changed by what came after
            assert np.shares_memory(x, seen[0][0]) and np.array_equal(x, then) and np.array_equal(x, sink.samples[:len(x)])
    finally:
        sink.close()
