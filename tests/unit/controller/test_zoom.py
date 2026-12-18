"""The zoom window of the frequency plots: what is drawn of it, and that it changes nothing that is measured"""
import numpy as np
import pytest

from pyspecan.plots import PlotSet, Source
from pyspecan.plots.settings import HAVE_RPPS


class Model:
    def __init__(self, nfft=16384, fs=1.0e6, cf=100.0e6):
        self.samples = np.empty(0, dtype=np.complex64)
        self.samples_b = None
        self.nfft, self.fs, self.cf = nfft, fs, cf
    def get_fs(self): return self.fs
    def get_cf(self): return self.cf
    def get_nfft(self): return self.nfft
    def get_overlap(self): return 0.5


def noise(n, seed=0):
    rng = np.random.default_rng(seed)
    return (0.01 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))).astype(np.complex64)


def setup(name="PSD", nfft=16384, **kw):
    model = Model(nfft)
    source = Source(model)
    plots = PlotSet(source)
    pid = plots.add(name, **kw)
    def feed(x):
        model.samples = x
        source.tick()
        return plots.update().get(pid)
    return model, plots, pid, feed


def inside(trace, lo, hi):
    return int(((trace.x >= lo) & (trace.x <= hi)).sum())


def test_the_points_are_spent_on_the_window():
    _, plots, pid, feed = setup()
    lo, hi = 100.10e6, 100.15e6
    whole = feed(noise(16384)).axes[0].traces[-1]
    plots.set(pid, "view", f"{lo}:{hi}")
    ax = feed(noise(16384, 1)).axes[0]
    t = ax.traces[-1]
    assert (ax.xmin, ax.xmax) == (99.5e6, 100.5e6) # the axis is still the span, the view draws its window of it
    assert inside(whole, lo, hi) < 60
    assert inside(t, lo, hi) > 600
    assert np.all(np.diff(t.x) > 0) and t.x[0] < 99.6e6 and t.x[-1] > 100.4e6


@pytest.mark.parametrize("view", ["", "200M:201M", "99M:101M"])
def test_no_window_outside_the_span_or_around_it(view):
    _, plots, pid, feed = setup()
    plots.set(pid, "view", view)
    assert plots.get(pid).window_hz() is None


@pytest.mark.parametrize("view", ["100M", "101M:100M", "a:b", "1:2:3"])
def test_a_bad_window_is_refused(view):
    _, plots, pid, _ = setup()
    with pytest.raises(ValueError):
        plots.set(pid, "view", view)


def test_a_window_holds_across_a_retune_that_still_reaches_it():
    model, plots, pid, _ = setup()
    plots.set(pid, "view", "100.3M:100.4M")
    model.cf = 100.2e6
    assert plots.get(pid).window_hz() == (100.3e6, 100.4e6)


def test_linked_plots_zoom_together():
    _, plots, pid, _ = setup()
    other = plots.add("Spectrogram")
    plots.link(other, pid)
    plots.set(pid, "view", "100.1M:100.2M")
    assert plots.get(other).view == "100.1M:100.2M"


def test_a_window_is_not_saved():
    _, plots, pid, _ = setup()
    plots.set(pid, "view", "100.1M:100.2M")
    assert "view" not in plots.to_spec().tabs[0].root.settings


def test_drawing_again_for_a_zoom_does_not_average_the_block_twice():
    _, plots, pid, feed = setup(t1_mode="average", avg_count=100)
    feed(noise(16384))
    feed(noise(16384, 1))
    plot = plots.get(pid)
    assert plot._traces[0].avg.n == 2
    before = plot.trace_data(0).copy()
    plots.set(pid, "view", "100.1M:100.2M")
    plots.update()
    assert plot._traces[0].avg.n == 2
    assert np.array_equal(plot.trace_data(0), before)


def test_markers_read_the_same_zoomed_or_not():
    _, plots, pid, feed = setup()
    plots.get(pid).markers.add("channel", freq="100.3M", bw="100k")
    x = noise(16384)
    a = feed(x).table
    plots.set(pid, "view", "100.1M:100.12M")
    b = plots.update()[pid].table
    assert a == b


@pytest.mark.skipif(not HAVE_RPPS, reason="the selection is one of the DSP plots' settings")
def test_a_power_meter_without_a_band_measures_the_selection():
    model, plots, pid, feed = setup("Power Meter", unit="dBFS")
    n = np.arange(1 << 16)
    x = (noise(1 << 16) + 0.5 * np.exp(2j * np.pi * 0.2 * n)).astype(np.complex64) # a tone at 100.2 MHz
    band = lambda f: dict(f.readout)["Band"]
    assert "1 MHz" in band(feed(x))
    plots.set_global("dsp_freq", "99.7M")
    plots.set_global("dsp_bw", "50k")
    assert "50 kHz at 99.7 MHz" in band(feed(x))
    plots.set(pid, "bw", "100k") # a band of its own wins
    assert "100 kHz at 100 MHz" in band(feed(x))


def two_tones(n, fs=1.0e6):
    """Two tones 150 Hz apart around 100.2 MHz: one bin at 16384 points (61 Hz bins, a Blackman window), two when finer"""
    t = np.arange(n) / fs
    return (noise(n) + 0.3 * (np.exp(2j * np.pi * 200_000 * t) + np.exp(2j * np.pi * 200_150 * t))).astype(np.complex64)


def test_zooming_past_the_bins_resolves_two_close_tones():
    model, plots, pid, feed = setup(nfft=4096)
    plots.set(pid, "view", "100.199M:100.2015M")
    x = two_tones(1 << 18)
    frame = None
    for k in range(4):
        frame = feed(x[k << 16:(k + 1) << 16])
    zoom = next(t for t in frame.axes[0].traces if t.name == "zoom")
    at = lambda f: float(zoom.y[np.argmin(np.abs(zoom.x - f))])
    between = float(zoom.y[(zoom.x > 100_200_060) & (zoom.x < 100_200_090)].min())
    assert at(100_200_000) - between > 10 and at(100_200_150) - between > 10
    assert "Zoom RBW" in dict(frame.readout)


def test_no_finer_trace_while_the_bins_are_enough():
    _, plots, pid, feed = setup()
    plots.set(pid, "view", "99.9M:100.1M")
    frame = feed(noise(16384))
    assert not [t for t in frame.axes[0].traces if t.name == "zoom"]


def test_a_radios_samples_are_kept_only_while_a_plot_zooms():
    model, plots, pid, feed = setup(nfft=1024)
    src = plots.source
    feed(noise(4096))
    assert len(src._ring) == 0
    plots.set(pid, "view", "100.1M:100.102M")
    feed(noise(4096))
    feed(noise(4096, 1))
    assert len(src.back(1 << 20)) == 8192
    plots.set(pid, "view", "")
    for _ in range(60):
        feed(noise(4096))
    assert len(src._ring) == 0


def test_samples_do_not_join_across_a_gap():
    model, plots, pid, feed = setup(nfft=1024)
    src = plots.source
    src.want_back(1 << 16)
    feed(noise(4096))
    src.want_back(1 << 16)
    feed(noise(4096, 1))
    before = src.mark()
    model.samples = noise(4096, 2)
    src.tick(contiguous=False)
    assert np.array_equal(src.back(1 << 16), noise(4096, 2))
    assert np.array_equal(src.back(1 << 16, before), np.concatenate((noise(4096), noise(4096, 1)))) # still there, on its side
    model.cf = 101e6 # another tuning: nothing from before is of use
    model.samples = noise(4096, 3)
    src.tick(contiguous=False)
    assert len(src.back(1 << 16, before)) == 0


def test_a_paused_file_zooms_finer_than_its_block(tmp_path):
    from test_controller import make
    path = tmp_path / "tones.cf32"
    fs = 10_000
    t = np.arange(8 * fs) / fs
    (np.exp(2j * np.pi * 1000 * t) + np.exp(2j * np.pi * 1030 * t)).astype(np.complex64).tofile(path)
    c = make(path, sweep="50")
    pid = c.add_plot("PSD")
    for _ in range(60): # 3 s in, then stopped
        c.sink.next(500)
    c.source.tick()
    c.render()
    at = c.sink.cur_samp
    c.set_plot(pid, "view", "980:1050")
    frame = c.render()[pid]
    assert c.sink.cur_samp == at # read behind the block, the position left alone
    zoom = next(tr for tr in frame.axes[0].traces if tr.name == "zoom")
    level = lambda f: float(zoom.y[np.argmin(np.abs(zoom.x - f))])
    assert level(1000) - level(1015) > 10 and level(1030) - level(1015) > 10


def test_persistence_draws_its_window():
    model, plots, pid, feed = setup("Persistence", nfft=4096)
    plots.set(pid, "view", "100.1M:100.3M")
    im = feed(noise(1 << 15)).axes[0].image
    assert im.x is not None and abs(im.x[0] - 100.1e6) < 500 and abs(im.x[1] - 100.3e6) < 1000
    plots.set(pid, "view", "")
    assert feed(noise(1 << 15, 1)).axes[0].image.x is None


def test_a_spectrograms_history_is_redrawn_finer():
    model, plots, pid, feed = setup("Spectrogram", nfft=4096)
    x = two_tones(1 << 19)
    block = lambda k: x[k << 16:(k + 1) << 16]
    plots.source.want_back(1 << 18) # the samples are being kept before the zoom
    for k in range(4):
        plots.source.want_back(1 << 18)
        feed(block(k))
    plots.set(pid, "view", "100.199M:100.2015M")
    frame = plots.update()[pid] # paused: the same block, drawn again
    im = frame.axes[0].image
    assert im.clear and im.x is not None and len(im.data) == 4
    assert dict(frame.readout)["Zoom rows"] == "4 of 4 at this RBW"
    f = im.x[0] + np.arange(im.data.shape[1]) * ((im.x[1] - im.x[0]) / im.data.shape[1])
    col = lambda hz: int(np.argmin(np.abs(f - hz)))
    row = im.data[-1].astype(int)
    assert row[col(100_200_000)] > row[col(100_200_075)] + 30 and row[col(100_200_150)] > row[col(100_200_075)] + 30
    im = feed(block(4)).axes[0].image # one more row is one more row
    assert not im.clear and len(im.data) == 1 and im.x is not None
    plots.set(pid, "view", "")
    im = plots.update()[pid].axes[0].image
    assert im.clear and im.x is None and im.data.shape == (5, 4096)


def test_rows_from_before_their_samples_were_kept_are_stretched():
    model, plots, pid, feed = setup("Spectrogram", nfft=4096)
    for k in range(3):
        feed(noise(1 << 16, k))
    plots.set(pid, "view", "100.199M:100.2015M")
    feed(noise(1 << 16, 3))
    frame = feed(noise(1 << 16, 4))
    sharp = dict(frame.readout)["Zoom rows"]
    assert sharp.endswith("of 5 at this RBW") and int(sharp.split()[0]) in (1, 2)
