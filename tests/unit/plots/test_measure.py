import os

import numpy as np
import pytest

from pyspecan import measure as m
from pyspecan import settings
from pyspecan.measure import channel, windows

N = 4096
FS = 1e6

def _spectra(x, name):
    w = windows.window(name, len(x))
    return np.fft.fftshift(np.fft.fft(x * w))[None], w

def _noise(n, var, seed=0):
    r = np.random.default_rng(seed)
    return np.sqrt(var / 2) * (r.standard_normal(n) + 1j * r.standard_normal(n))

@pytest.mark.parametrize("name,expect,tol", [("rect", 1.0, 1e-9), ("hanning", 1.5, 0.01), ("blackman", 1.73, 0.01), ("flattop", 3.77, 0.02)])
def test_enbw(name, expect, tol):
    assert m.enbw(windows.window(name, 8192)) == pytest.approx(expect, abs=tol)

def test_flattop_tone_amplitude():
    A = 0.5
    k = np.arange(N)
    for off in (0.0, 0.25, 0.5):
        x = A * np.exp(2j * np.pi * (300 + off) * k / N)
        sp, w = _spectra(x, "flattop")
        db = m.scale(sp, FS, w, "dBFS")[0]
        assert db.max() == pytest.approx(20*np.log10(A), abs=0.1)

def test_full_scale_tone_is_0dbfs():
    x = np.exp(2j * np.pi * 300 * np.arange(N) / N)
    for name in windows.WindowLUT:
        sp, w = _spectra(x, name)
        assert m.scale(sp, FS, w, "dBFS")[0].max() == pytest.approx(0.0, abs=0.01)

def test_dbm_calibration():
    sp, w = _spectra(np.exp(2j * np.pi * 300 * np.arange(N) / N), "hanning")
    assert m.scale(sp, FS, w, "dBm", cal_db=-10, ext_gain_db=20)[0].max() == pytest.approx(-30, abs=0.01)

def test_voltage_units_are_dbm_across_50_ohm():
    sp, w = _spectra(np.exp(2j * np.pi * 300 * np.arange(N) / N), "hanning")
    dbm = m.scale(sp, FS, w, "dBm", cal_db=-10)[0].max()
    assert m.scale(sp, FS, w, "dBuV", cal_db=-10)[0].max() == pytest.approx(dbm + 106.99, abs=0.01)
    assert m.scale(sp, FS, w, "dBmV", cal_db=-10)[0].max() == pytest.approx(dbm + 46.99, abs=0.01)
    assert m.scale(sp, FS, w, "dBuV", cal_db=-10, ext_gain_db=20)[0].max() == pytest.approx(dbm + 106.99 - 20, abs=0.01)
    from pyspecan.measure import units
    assert units.POWER_UNIT["dBuV"] == "dBuV" and units.DENSITY_UNIT["dBmV"] == "dBmV/Hz"

@pytest.mark.parametrize("name", list(windows.WindowLUT))
def test_noise_density(name):
    var = 0.25
    rows = np.vstack([_spectra(_noise(N, var, s), name)[0] for s in range(200)])
    w = windows.window(name, N)
    db = m.scale(rows, FS, w, "dB/Hz")
    mean = m.lin_to_db(np.mean(m.db_to_lin(db)))
    assert mean == pytest.approx(10*np.log10(var/FS), abs=0.14)

def test_full_band_power_and_rbw():
    var = 0.25
    sp, w = _spectra(_noise(N, var), "blackman")
    lin = m.db_to_lin(m.scale(sp, FS, w, "dB/Hz")[0])
    freqs = np.fft.fftshift(np.fft.fftfreq(N, 1/FS))
    assert m.band_power(lin, freqs, -FS/2, FS/2) == pytest.approx(var, rel=0.1)
    assert m.rbw(FS, N, w) == pytest.approx(1.73 * FS / N, rel=0.01)

def _bandlimited(n, lo, hi, seed=1):
    spec = np.fft.fftshift(np.fft.fft(_noise(n, 1.0, seed)))
    f = np.fft.fftshift(np.fft.fftfreq(n, 1/FS))
    spec[(f < lo) | (f >= hi)] = 0
    return np.fft.ifft(np.fft.ifftshift(spec))

def _density(x, name="hanning", frames=40):
    n = 4096
    rows = np.vstack([_spectra(x[i*n:(i+1)*n], name)[0] for i in range(len(x)//n)][:frames])
    w = windows.window(name, n)
    lin = np.mean(m.db_to_lin(m.scale(rows, FS, w, "dB/Hz")), axis=0)
    return lin, np.fft.fftshift(np.fft.fftfreq(n, 1/FS))

def test_obw_and_acpr():
    x = _bandlimited(4096*40, -100e3, 100e3)
    lin, f = _density(x)
    lo, hi, _ = m.obw(lin, f, -FS/2, FS/2, 99)
    assert hi - lo == pytest.approx(200e3, rel=0.05)
    main, lower, upper = m.acpr(lin, f, 0, 180e3, [300e3])
    assert main > 0 and lower[0] < -40 and upper[0] < -40

def test_xdb_bw():
    f = np.linspace(-1, 1, 2001)
    y = -f**2 * 100
    lo, hi = m.xdb_bw(y, f, 1000, 26)
    assert hi == pytest.approx(np.sqrt(0.26), abs=1e-3) and lo == pytest.approx(-hi, abs=1e-3)

def test_ccdf():
    c = m.CCDF()
    c.update(np.exp(2j * np.pi * 0.01 * np.arange(10000)) * 0.3)
    s = c.stats()
    assert abs(s["papr"]) < 0.01 and abs(s["p1"]) < 0.3
    g = m.CCDF()
    g.update(_noise(500000, 1.0))
    assert g.stats()["p1"] == pytest.approx(6.6, abs=0.3)
    x, p = g.curve()
    assert len(x) == len(p) and np.all(np.diff(p) <= 0)

def test_find_peaks():
    r = np.random.default_rng(0)
    y = r.standard_normal(2000) * 0.5 - 80
    for i, a in ((300, -20), (900, -30), (1500, -50)):
        y[i] = a
    idx = m.find_peaks(y, 5, excursion_db=6)
    assert list(idx) == [300, 900, 1500]
    assert list(m.find_peaks(y, 2)) == [300, 900]
    assert list(m.find_peaks(y, 5, threshold=-40)) == [300, 900]
    pos, lvl = m.interp(np.array([-3.0, 0.0, -1.0]), 1)
    assert 1 < pos < 1.5 and lvl >= 0

def test_detector():
    y = np.arange(100, dtype=float)
    x, p = m.reduce(y, 10, "peak")
    assert list(p) == list(range(9, 100, 10)) and len(x) == 10
    assert list(m.reduce(y, 10, "neg")[1]) == list(range(0, 100, 10))
    assert m.reduce(y, 0)[1] is y or np.array_equal(m.reduce(y, 0)[1], y)
    flat = np.full(100, -30.0)
    assert m.reduce(flat, 7, "rms")[1] == pytest.approx(-30.0)
    tone = np.full(100, -100.0); tone[3] = 0.0
    assert m.reduce(tone, 10, "rms")[1][0] == pytest.approx(-10.0, abs=0.01)
    assert m.reduce(np.vstack([y, y]), 10, "peak")[1].shape == (2, 10)

def test_averager():
    for mode in ("power", "log", "exp"):
        a = m.Averager(mode, 4)
        out = a.update(np.full((6, 16), -40.0))
        assert out == pytest.approx(-40.0)
    a = m.Averager("power", 2)
    a.update(np.array([[0.0] * 4]))
    out = a.update(np.array([[-100.0] * 4]))
    assert out[0] == pytest.approx(10*np.log10(0.5 + 0.5e-10), abs=1e-6) and a.n == 2
    a.update(np.array([[-100.0] * 4]))
    assert a.update(np.array([[-100.0] * 4]))[0] == pytest.approx(-100.0, abs=0.01)
    a.reset()
    assert a.n == 0
    assert m.Averager("off").update(np.array([[1.0, 2.0]])).tolist() == [1.0, 2.0]

# --- trigger --- #
from pyspecan.measure import trigger as trig


def test_trigger_finds_edges_interpolated():
    ramp = np.array([-1.0, -0.5, 0.0, 0.5, 1.0, 0.5, 0.0, -0.5, -1.0])
    np.testing.assert_allclose(trig.find(ramp, 0.25, "rising"), [2.5])
    np.testing.assert_allclose(trig.find(ramp, 0.25, "falling"), [5.5])

def test_trigger_on_sine_and_spacing():
    sig = np.sin(2*np.pi*np.arange(1000)/100 + 0.1)
    rising = trig.find(sig, 0.0, "rising")
    assert len(rising) == 10
    np.testing.assert_allclose(np.diff(rising), 100, atol=1e-3)
    thinned = trig.find(sig, 0.0, "rising", spacing=250)
    np.testing.assert_allclose(np.diff(thinned), 300, atol=1e-3) # next crossing at least 250 later
    with pytest.raises(ValueError):
        trig.find(sig, 0.0, "sideways")

def test_trigger_signal_sources():
    x = np.array([3+4j], dtype=np.complex64)
    assert trig.signal(x, "I")[0] == 3 and trig.signal(x, "Q")[0] == 4 and trig.signal(x, "Mag")[0] == 5

def test_envelope_keeps_short_spikes():
    sig = np.zeros(10_000)
    sig[1234] = 7.0
    sig[8000] = -3.0
    mn, mx = trig.envelope(sig, 100)
    assert len(mn) == len(mx) == 100
    assert mx.max() == 7.0 and mn.min() == -3.0
    assert np.count_nonzero(mx) == 1 and np.count_nonzero(mn) == 1
    small = np.arange(5.0)
    assert trig.envelope(small, 100)[0] is small

# --- gate --- #
def test_gate_spans_open_on_the_level_with_delay_and_length():
    p = np.full(100, -60.0)
    p[20:50] = p[70:90] = -10.0
    assert m.trigger.gate_spans(p, -30.0) == [(20, 50), (70, 90)]
    assert m.trigger.gate_spans(p, -30.0, delay=5) == [(25, 50), (75, 90)]
    assert m.trigger.gate_spans(p, -30.0, delay=5, length=10) == [(25, 35), (75, 85)]
    assert m.trigger.gate_spans(p, 0.0) == []
    p[:5] = -10.0 # on from the start: no edge to delay from
    assert m.trigger.gate_spans(p, -30.0, delay=5)[0] == (0, 5)

def test_gate_frames_fit_inside_the_spans():
    starts = m.trigger.frame_starts([(10, 50), (60, 70), (100, 164)], 16)
    np.testing.assert_array_equal(starts, [10, 26, 100, 116, 132, 148]) # 148 ends at 164, the span's end

def test_gate_power_and_auto_level():
    x = np.zeros(1000, complex)
    x[300:600] = 1.0
    p = m.trigger.power_db(x)
    assert p[400] == pytest.approx(0.0) and p[100] < -200
    assert m.trigger.power_db(x, 10)[305] == pytest.approx(10 * np.log10(0.6), abs=1e-6) # smoothed over 10
    lvl = m.trigger.auto_level(m.trigger.power_db(x + 1e-3))
    assert -60 < lvl < 0

# --- autocorrelation --- #
def test_autocorr_is_one_at_zero_and_peaks_at_the_period():
    rng = np.random.default_rng(0)
    word = rng.standard_normal(37) + 1j * rng.standard_normal(37)
    x = np.tile(word, 40) + 0.3 * (rng.standard_normal(37 * 40) + 1j * rng.standard_normal(37 * 40))
    r = m.correlate.autocorr(x, 200)
    assert r[0] == pytest.approx(1.0) and len(r) == 201
    lag, v = m.correlate.peaks(r, 1)[0]
    assert lag == 37 and v > 0.8

def test_autocorr_of_noise_has_no_peak_over_its_floor():
    rng = np.random.default_rng(1)
    n = 20000
    r = m.correlate.autocorr(rng.standard_normal(n) + 1j * rng.standard_normal(n), 500)
    assert m.correlate.lobe_end(r) <= 2
    assert m.correlate.peaks(r, 3, floor=4 / np.sqrt(n)) == []

def test_autocorr_removes_dc():
    x = np.ones(1000) + 0.01 * np.random.default_rng(2).standard_normal(1000)
    assert m.correlate.autocorr(x, 10, remove_dc=False)[5] > 0.99
    assert m.correlate.autocorr(x, 10)[5] < 0.2

def test_nfft_for_rbw_is_the_power_of_two_nearest_in_ratio():
    from pyspecan.measure import units
    for target in (500.0, 3e3, 30e3):
        n = units.nfft_for_rbw(1e6, target, "blackman")
        assert n & (n - 1) == 0
        got = units.rbw(1e6, n, windows.window("blackman", n))
        assert 0.7 < got / target < 1.42, (target, n, got) # nearest power of two: within a factor of sqrt 2
    assert units.nfft_for_rbw(1e6, 1e-3) == 2**20 and units.nfft_for_rbw(1e6, 1e9) == 4 # clamped to 2**20 .. 2**2
    assert units.nfft_for_rbw(1e6, 3e3, "rect") < units.nfft_for_rbw(1e6, 3e3, "flattop") # a wider window needs more bins

def test_average_detector_reads_under_rms_on_noise():
    from pyspecan.measure import detector
    rng = np.random.default_rng(0)
    y = 10 * np.log10(rng.exponential(1.0, 6000)) # noise power bins in dB
    _, avg = detector.reduce(y, 3, "average")
    _, rms = detector.reduce(y, 3, "rms")
    assert np.all(avg < rms) and 0.5 < float(np.mean(rms - avg)) < 3.0 # the mean envelope is under the rms (about 1 dB on noise)
    tone = np.full(10, -20.0)
    assert detector.reduce(tone, 2, "average")[1] == pytest.approx([-20.0, -20.0])

def _pulses(n_rows, every, dt_amp=1.0):
    rows = np.full((n_rows, 1), -120.0) # dB
    rows[::every] = 20 * np.log10(dt_amp)
    return rows

def test_quasi_peak_reads_a_carrier_at_its_peak_and_a_slow_pulse_train_under_it():
    from pyspecan.measure import quasipeak as qp
    band = qp.band_for(1e6) # band B: charge 1 ms, discharge 160 ms, meter 160 ms
    assert band.name == "B" and qp.band_for(50e3).name == "A" and qp.band_for(100e6).name == "C/D" and qp.band_for(1e6, "A").name == "A"
    dt = 1e-3
    cw = qp.Weighting("quasi-peak", band, dt).update(np.zeros((3000, 1))) # a steady 0 dB carrier
    assert cw[0] == pytest.approx(0.0, abs=0.2)
    fast = qp.Weighting("quasi-peak", band, dt).update(_pulses(3000, 2)) # a pulse every 2 ms
    slow = qp.Weighting("quasi-peak", band, dt).update(_pulses(3000, 100)) # every 100 ms
    assert slow[0] < fast[0] < cw[0] + 0.2 # the slower the pulses the lower the reading, none over the peak
    slower = qp.Weighting("quasi-peak", band, dt).update(_pulses(6000, 1000)) # one a second
    assert slow[0] < -3 and slower[0] < slow[0] - 5 # a 10 Hz train reads under its peak, a 1 Hz one well under that

def test_cispr_average_is_the_mean_of_the_envelope_and_under_quasi_peak():
    from pyspecan.measure import quasipeak as qp
    band, dt = qp.band_for(1e6), 1e-3
    rows = _pulses(3000, 10)
    av = qp.Weighting("average", band, dt).update(rows)[0]
    q = qp.Weighting("quasi-peak", band, dt).update(rows)[0]
    mean_env_db = 20 * np.log10(0.1) # one row in ten is 1, the rest nothing
    assert av == pytest.approx(mean_env_db, abs=1.5) and av < q < 0.2
    with pytest.raises(ValueError):
        qp.Weighting("peak", band, dt)
    w = qp.Weighting("average", band, dt)
    w.update(np.zeros((2, 4)))
    assert w.update(np.zeros((1, 8))).shape == (8,) # another FFT size starts over

def test_zero_span_reads_a_tone_at_its_level_and_rejects_what_is_outside_the_rbw():
    from pyspecan.measure import zerospan
    fs, n = 1e6, 40_000
    t = np.arange(n) / fs
    tone = (0.1 * np.exp(2j * np.pi * 120e3 * t)).astype(np.complex64) # -20 dBFS, 120 kHz above the center
    h = zerospan.taps(fs, 10e3)
    assert h.sum() == pytest.approx(1.0) and len(h) % 2 == 1
    on = zerospan.detect(tone, fs, 120e3, 10e3)
    assert len(on) == n - len(h) + 1 and np.allclose(on, -20.0, atol=0.01) # unity gain at the frequency
    assert zerospan.detect(tone, fs, 0.0, 10e3).max() < -80 # the filter keeps the tone 120 kHz away out
    half = zerospan.detect(tone, fs, 120e3 + 5e3, 10e3) # the -3 dB point of the filter
    assert half.mean() == pytest.approx(-23.0, abs=0.14)
    noise = (np.random.default_rng(0).standard_normal(n) + 1j * np.random.default_rng(1).standard_normal(n)).astype(np.complex64) / np.sqrt(2)
    got = 10 * np.log10(np.mean(10 ** (zerospan.detect(noise, fs, 0.0, 10e3) / 10)))
    assert got == pytest.approx(10 * np.log10(zerospan.enbw(10e3) / fs), abs=0.4) # white noise: power per Hz times the noise bandwidth
    assert zerospan.detect(tone[:50], fs, 0.0, 100.0).size == 0 # a block shorter than the filter
    with pytest.raises(ValueError):
        zerospan.taps(fs, 0.0)

def test_level_offset_calibrates_and_divides_a_density_by_the_noise_bandwidth():
    from pyspecan.measure import units
    assert units.level_offset("dBFS") == 0.0
    assert units.level_offset("dBm", -10.0, 3.0) == pytest.approx(-13.0)
    assert units.level_offset("dBuV", -10.0) == pytest.approx(-10.0 + 106.99, abs=0.01)
    assert units.level_offset("dBm/Hz", -10.0, 0.0, 1e4) == pytest.approx(-10.0 - 40.0)
    assert units.level_offset("dB/Hz", -10.0, 0.0, 100.0) == pytest.approx(-20.0)
    with pytest.raises(ValueError):
        units.level_offset("dB/Hz")
    with pytest.raises(ValueError):
        units.level_offset("furlongs")


def _pulse_train(fs=1e6, n=20000, width=1000, period=4000, first=500, rise=40, droop=0.0, noise=0.0, seed=0):
    t = np.zeros(n)
    for s in range(first, n - period, period):
        ramp = np.clip(np.arange(width + 2 * rise) / rise, 0, 1) * np.clip((width + 2 * rise - np.arange(width + 2 * rise)) / rise, 0, 1)
        ramp = ramp * (1 - droop * np.linspace(0, 1, len(ramp)))
        t[s:s + len(ramp)] = ramp
    t = 0.05 + 0.95 * t
    return t + noise * np.random.default_rng(seed).standard_normal(n)

def test_pulse_measure_finds_width_period_and_edges():
    from pyspecan.measure import pulse
    fs = 1e6
    env = _pulse_train(fs)
    ps, base, top = pulse.measure(env, fs)
    assert len(ps) >= 4
    assert base == pytest.approx(0.05, abs=0.03) and top == pytest.approx(1.0, abs=0.03)
    p = ps[0]
    assert p.start == pytest.approx(520 / fs, abs=3e-6) # the 50% point of a 40 sample ramp
    assert p.width == pytest.approx(1040 / fs, rel=0.03)
    assert p.rise == pytest.approx(0.8 * 40 / fs, rel=0.14)
    assert p.fall == pytest.approx(0.8 * 40 / fs, rel=0.14)
    assert p.period == pytest.approx(4000 / fs, rel=1e-3) and p.duty == pytest.approx(0.26, abs=0.02)
    assert ps[-1].period is None
    assert p.droop == pytest.approx(0.0, abs=0.03)

def test_pulse_measure_droop_and_nothing_in_a_steady_carrier():
    from pyspecan.measure import pulse
    ps, _, _ = pulse.measure(_pulse_train(droop=0.2), 1e6)
    assert ps[0].droop == pytest.approx(0.12, abs=0.05) # the first to the last quarter of a 20% sag
    assert pulse.measure(np.ones(5000) + 0.01 * np.random.default_rng(1).standard_normal(5000), 1e6)[0] == []
    assert pulse.measure(np.ones(2), 1e6)[0] == []

def test_pulse_measure_skips_pulses_cut_by_the_record():
    from pyspecan.measure import pulse
    env = _pulse_train()[700:20000 - 2500] # cut inside the first pulse and inside the last
    ps, _, _ = pulse.measure(env, 1e6)
    assert len(ps) == 3 and all(p.start > 1e-3 for p in ps)


def test_correction_table_parses_interpolates_and_rejects_bad_files(tmp_path):
    from pyspecan.measure import correction
    t = correction.parse("# antenna\nfreq,factor\n30M, 10\n100M, 20\n1G, 30 # high\n")
    assert list(t.freq) == [30e6, 100e6, 1e9]
    assert t.at([30e6, 65e6, 100e6, 10e6, 2e9]) == pytest.approx([10, 15, 20, 10, 30]) # held at the ends
    assert t.covers(40e6, 900e6) and not t.covers(10e6, 900e6)
    for bad, word in (("", "no points"), ("1M, 1\n1M, 2", "increase"), ("1M\n", "expected"), ("1M, 1\nx, y", "line 2")):
        with pytest.raises(ValueError, match=word):
            correction.parse(bad)
    f = tmp_path / "af.csv"
    f.write_text("1M, 5\n2M, 7\n")
    assert correction.load(str(f)).at([1.5e6])[0] == pytest.approx(6.0)
    f.write_text("1M, 5\n2M, 9\n")
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 2_000_000_000)) # a coarse clock (Windows) can give both writes one time
    assert correction.load(str(f)).at([1.5e6])[0] == pytest.approx(7.0) # read again after a change
    with pytest.raises(ValueError, match="can not read"):
        correction.load(str(tmp_path / "missing.csv"))


def test_noise_figure_y_factor_matches_the_textbook_values():
    from pyspecan.measure import noisefigure as nf
    # a 4 dB noise figure (F = 2.512) on a 15 dB ENR source reads Y = 1 + ENR / F
    F, enr = 10 ** 0.4, 10 ** 1.5
    cold, hot = np.full(8, 1.0), np.full(8, 1.0 + enr / F)
    r = nf.measure(hot, cold, 15.0)
    assert r.nf_db == pytest.approx(np.full(8, 4.0), abs=1e-6) and r.gain_db is None
    assert r.y_db[0] == pytest.approx(10 * np.log10(1 + enr / F))
    # a source that made no difference has no noise figure
    assert np.isnan(nf.measure(cold, cold, 15.0).nf_db).all()
    # the ENR can be a table, one value a bin
    assert nf.measure(hot, cold, np.linspace(15, 15, 8)).nf_db == pytest.approx(r.nf_db)
    with pytest.raises(ValueError):
        nf.measure(np.ones(3), np.ones(4), 15.0)

def test_noise_figure_second_stage_correction_recovers_the_device():
    from pyspecan.measure import noisefigure as nf
    enr = 10 ** 1.5
    f_rx, f_dut, g = 10 ** 0.8, 10 ** 0.3, 10 ** 2.0 # a 8 dB receiver behind a 3 dB, 20 dB device
    f_sys = f_dut + (f_rx - 1) / g
    # power at the receiver's input reference: kTB(F) for cold, plus the source's ENR kTB amplified for hot
    cal_cold, cal_hot = f_rx, f_rx + enr
    cold = g * f_sys # the device and receiver behind it, referred to the input
    hot = g * (f_sys + enr)
    r = nf.measure(np.array([hot]), np.array([cold]), 15.0, np.array([cal_hot]), np.array([cal_cold]))
    assert r.gain_db[0] == pytest.approx(20.0, abs=1e-6)
    assert r.nf_db[0] == pytest.approx(3.0, abs=1e-6)
    assert r.system_db[0] == pytest.approx(10 * np.log10(f_sys))


def test_raised_cosine_power_through_a_root_raised_cosine_filter():
    from pyspecan.measure import channel
    f = np.linspace(-10e6, 10e6, 4001)
    flat = np.ones_like(f) # white noise: 1 W/Hz
    # the noise bandwidth of the filter is its rate, whatever the roll-off
    for alpha in (0.22, 0.5, 1.0):
        assert channel.filtered_power(flat, f, 0.0, 3.84e6, alpha) == pytest.approx(3.84e6, rel=2e-3)
    w = channel.raised_cosine(f, 0.0, 3.84e6, 0.22)
    assert w[np.argmin(np.abs(f))] == 1.0 and w[np.argmin(np.abs(f - 2.5e6))] == 0.0 and 0 < w[np.argmin(np.abs(f - 1.92e6))] < 1
    with pytest.raises(ValueError):
        channel.raised_cosine(f, 0.0, 1e6, 0.0)
    # a carrier's skirt in the adjacent channel is weighed down by the filter: less than the rectangle holds
    dens = np.where(np.abs(f) < 1.9e6, 1.0, 1e-3) * np.where(np.abs(f - 5e6) < 2.5e6, 1.0, 1.0)
    rect = channel.acpr(dens, f, 0.0, 3.84e6, [5e6])
    rrc = channel.acpr(dens, f, 0.0, 3.84e6, [5e6], alpha=0.22)
    assert rrc[1][0] == pytest.approx(rect[1][0], abs=1.5)


def test_allan_deviation_of_white_frequency_noise_falls_as_one_over_root_tau():
    from pyspecan.measure import stability
    rng = np.random.default_rng(4)
    tau0, n = 1e-3, 1 << 15
    y = 1e-9 * rng.standard_normal(n) # fractional frequency: white
    x = np.cumsum(y) * tau0           # the time error it integrates to
    tau, adev = stability.allan(x, tau0)
    assert tau[0] == tau0 and len(tau) >= 8
    assert adev[0] == pytest.approx(1e-9, rel=0.1) # one sample averages nothing: the noise's own deviation
    slope = np.polyfit(np.log10(tau[:8]), np.log10(adev[:8]), 1)[0]
    assert slope == pytest.approx(-0.5, abs=0.08)
    assert len(stability.allan(np.zeros(3), 1.0)[0]) == 0 # too short to difference

def test_stability_reads_the_drift_and_the_allan_deviation_of_a_carrier():
    from pyspecan.measure import stability
    fs, n = 100e3, 200_000
    t = np.arange(n) / fs
    drift = 50.0 # Hz per second
    x = np.exp(2j * np.pi * (10e3 * t + 0.5 * drift * t ** 2))
    s = stability.analyze(x, fs, 5e3, 100e6)
    assert s.drift == pytest.approx(drift, rel=0.05)
    assert s.carrier_hz == pytest.approx(10e3 + drift * t[-1] / 2, abs=5)
    assert s.adev[0] > 0 and s.adev[-1] > s.adev[0] # a pure drift grows with tau
    with pytest.raises(ValueError):
        stability.analyze(x[:100], fs, 5e3, 100e6)
    with pytest.raises(ValueError):
        stability.analyze(x, fs, 0, 100e6)


def _tone_blocks(kind, fs=240_000, n=120_000, block=24_000, fc=30_000.0, fm=1_000.0, dev=5_000.0, depth=0.5, sb=None):
    t = np.arange(n) / fs
    if kind == "AM":
        x = (1 + depth * np.sin(2 * np.pi * fm * t)) * np.exp(2j * np.pi * fc * t)
    elif kind == "FM":
        x = np.exp(1j * (2 * np.pi * fc * t - (dev / fm) * np.cos(2 * np.pi * fm * t)))
    else: # one sideband: a tone `fm` above (USB) or below (LSB) the carrier frequency
        x = np.exp(2j * np.pi * (fc + (fm if kind == "USB" else -fm)) * t)
    return [x[i:i + block].astype(np.complex64) for i in range(0, n, block)]

def _pitch(audio, rate):
    spec = np.abs(np.fft.rfft(audio * np.hanning(len(audio))))
    k = int(np.argmax(spec[5:])) + 5
    return k * rate / len(audio), float(np.sqrt(np.mean(audio ** 2)))

def test_demodulator_recovers_the_tone_in_every_mode_across_block_joins():
    from pyspecan.measure import audio
    for kind, mode, bw in (("AM", "AM", 10e3), ("FM", "NFM", 12.5e3), ("USB", "USB", 2.8e3), ("LSB", "LSB", 2.8e3)):
        d = audio.Demodulator(mode, 240_000, offset=30_000, bw=bw)
        out = np.concatenate([d.process(b) for b in _tone_blocks(kind)])
        assert len(out) == pytest.approx(120_000 / 240_000 * 48_000, rel=0.02) # the audio rate, whatever the block size
        body = out[4800:] # past the filters' and gain's settling
        hz, rms = _pitch(body, 48_000)
        assert hz == pytest.approx(1000.0, abs=30), mode
        assert 0.1 < rms <= 1.0, mode
        # no clicks at the joins: nothing in the stream jumps by far more than the tone's own slope allows
        assert np.max(np.abs(np.diff(body))) < 0.45, mode

def test_demodulator_fm_is_scaled_by_its_deviation_and_wrong_input_is_an_error():
    from pyspecan.measure import audio
    d = audio.Demodulator("NFM", 240_000, offset=30_000, bw=12.5e3)
    out = np.concatenate([d.process(b) for b in _tone_blocks("FM", dev=2_500.0)])[4800:]
    assert np.max(np.abs(out)) == pytest.approx(0.5, abs=0.06) # half the deviation: half scale
    with pytest.raises(ValueError):
        audio.Demodulator("QAM", 240_000)
    with pytest.raises(ValueError):
        audio.Demodulator("AM", 240_000, offset=120_000, bw=10e3)
    with pytest.raises(ValueError):
        audio.Demodulator("AM", 240_000, bw=0.5e6)
    assert len(audio.Demodulator("AM", 240_000).process(np.zeros(0, np.complex64))) == 0

# --- CISPR filters and uneven grids --- #
def test_the_cispr_bands_and_their_6db_filter():
    from pyspecan.measure import cispr
    assert [cispr.band_for(f).name for f in (5e3, 100e3, 1e6, 100e6, 2e9)] == ["A", "A", "B", "C/D", "E"]
    assert cispr.band_for(0, "B").bw6 == 9e3
    with pytest.raises(ValueError):
        cispr.band_for(0, "Z")
    assert cispr.response_db(4.5e3, 9e3) == pytest.approx(-6.0) and cispr.response_db(0, 9e3) == 0
    df, n = 1e3, 2001
    tone = np.full(n, -200.0); tone[1000] = 0.0 # 0 dBm in one bin
    out = cispr.apply(tone, df, 9e3, df)
    assert out[1000] == pytest.approx(0.0, abs=0.01) and out[1000 + 4] == pytest.approx(-6 * (8 / 9) ** 2, abs=0.01) # 6 dB down at half the bandwidth
    noise = np.full(n, -100.0) # white: the filter reads the density times its noise bandwidth
    assert cispr.apply(noise, df, 9e3, df)[1000] == pytest.approx(-100 + 10 * np.log10(cispr.enbw(9e3) / df), abs=0.01)
    assert cispr.apply(noise - 10 * np.log10(df), df, 9e3, df, density=True)[1000] == pytest.approx(-100 - 10 * np.log10(df), abs=0.01)
    assert cispr.centre(tone[None, :], df, 9e3, df)[0] == pytest.approx(0.0, abs=0.01)
    assert cispr.centre(tone[None, :], df, 9e3, df, offset=-500e3)[0] < -100 # a filter 500 kHz off the tone reads the floor
    assert cispr.centre(tone[None, :], df, 9e3, df, offset=0.0)[0] > -1

def test_cispr_readings_of_a_steady_and_a_pulsed_envelope():
    from pyspecan.measure import cispr
    steady = cispr.readings(np.full(2000, -40.0), 1e-4, 100e6)
    assert steady["peak"] == -40 and steady["quasi-peak"] == pytest.approx(-40, abs=0.1) and steady["average"] == pytest.approx(-40, abs=0.1)
    pulses = np.full(4000, -80.0); pulses[::400] = -20.0
    r = cispr.readings(pulses, 1e-4, 100e6)
    assert r["peak"] == -20 and r["average"] < r["quasi-peak"] < r["peak"]
    assert cispr.readings(pulses, 1e-4, 2e9)["quasi-peak"] is None # not defined above 1 GHz

def test_channel_power_on_bins_of_different_width():
    f = np.concatenate((np.arange(0, 1000, 10.0), np.arange(1000, 2000, 50.0) + 25))
    w = np.concatenate((np.full(100, 10.0), np.full(20, 50.0)))
    dens = np.ones(len(f)) # 1 W/Hz everywhere
    assert channel.band_power(dens, f, -5, 2000, w) == pytest.approx(2000.0)
    assert channel.band_power(dens, f, 995, 1050, w) == pytest.approx(50.0) # the 5 Hz gap between the grids holds nothing
    assert channel.obw(dens, f, -5, 2000, 50.0, w)[2] == pytest.approx(2000.0)

def test_flatness_fits_a_roll_off_and_ignores_carriers():
    from pyspecan.measure.flatness import Flatness, fit
    n = 1024
    x = (np.arange(n) - n // 2) / (n / 2)              # -1 .. 1 across the band
    roll = -12.0 * np.abs(x) ** 8                      # a filter rolling off 12 dB at the edges
    rng = np.random.default_rng(0)
    trace = -90 + roll + rng.standard_normal(n)
    trace[300:304] += 50                               # a carrier: not part of the response
    got = fit(trace)
    assert abs(np.median(got[n // 4: 3 * n // 4])) < 0.2
    assert abs(got[310] - roll[310]) < 1.0            # the carrier is ignored
    assert abs(got[8] - roll[8]) < 2.5 and abs(got[-8] - roll[-8]) < 2.5
    assert fit(trace - 100 * (np.abs(x) > 0.99)).min() >= -settings.measure_flatness.MAX_DB   # held at MAX_DB
    flat = Flatness.measure(1e6, trace)
    assert flat.at(2e6, 512) is None                   # another rate: another filter
    assert len(flat.at(1e6, 4096)) == 4096             # any FFT size
    again = Flatness.measure(1e6, trace - flat.at(1e6, n), base=flat) # a store through the correction refines it
    np.testing.assert_allclose(again.gain_db, flat.gain_db, atol=1.0)
    assert abs(again.gain_db[0] - roll[0]) < abs(flat.gain_db[0] - roll[0]) # closer to the true edge


def test_counter_meets_its_own_uncertainty_and_adds_the_reference_in_quadrature():
    from pyspecan.measure import counter
    rng = np.random.default_rng(7)
    fs, n, f = 1e6, 1 << 16, 123456.789
    t = np.arange(n) / fs
    errs, sigma = [], 0.0
    for _ in range(60):
        x = 0.1 * np.exp(2j * np.pi * f * t + 1j * rng.uniform(0, 6.28)) + 0.05 * (rng.normal(size=n) + 1j * rng.normal(size=n))
        c = counter.count(x, fs)
        errs.append(c.freq - f)
        sigma = c.sigma
    assert abs(np.mean(errs)) < 3 * sigma / np.sqrt(60) + 0.01 and 0.6 * sigma < np.std(errs) < 1.6 * sigma
    assert counter.absolute(3.0, 1e9, 0.004) == pytest.approx(5.0)  # 3 Hz and 4 Hz of reference
    assert counter.absolute(3.0, 1e9, None) is None
    with pytest.raises(ValueError):
        counter.count(np.zeros(10, dtype=complex), fs)
    with pytest.raises(ValueError):
        counter.count(x, fs, lo=2e6, hi=3e6)
    assert counter.count(x + 0.08 * np.exp(2j * np.pi * -300e3 * t), fs, lo=-400e3, hi=-200e3).freq == pytest.approx(-300e3, abs=1.0)

def test_lockin_rejects_what_is_not_at_the_reference_and_follows_the_phase():
    from pyspecan.measure import lockin
    fs, n = 100e3, 100_000
    t = np.arange(n) / fs
    x = 0.3 * np.exp(1j * (2 * np.pi * 10e3 * t + np.deg2rad(40))) + 0.3 * np.exp(2j * np.pi * 12e3 * t)
    lk = lockin.lockin(x, fs, 10e3, 10e-3)
    assert lk.r[-1] == pytest.approx(0.3, abs=0.01) and lk.theta[-1] == pytest.approx(40.0, abs=2.0)
    assert lockin.lockin(x, fs, 10e3, 10e-3, phase=40.0).theta[-1] == pytest.approx(0.0, abs=2.0)
    assert lk.enbw == pytest.approx(50.0) and len(lk.time) == n - lk.taps + 1
    for tc in (0.0, 1e-9, 100.0):
        with pytest.raises(ValueError):
            lockin.lockin(x, fs, 10e3, tc)

def test_powermeter_band_aperture_and_scatter():
    from pyspecan.measure import powermeter
    fs, n = 1e6, 1 << 16
    t = np.arange(n) / fs
    x = 0.5 * np.exp(2j * np.pi * 100e3 * t)
    x[1000:1100] *= 4.0  # a pulse: 12 dB over the carrier
    p = powermeter.power(x, fs, aperture=100 / fs)
    assert p.peak == pytest.approx(6.02, abs=0.1) and p.crest == pytest.approx(12.0, abs=0.2)
    inband = powermeter.power(x, fs, offset=100e3, bw=20e3)
    assert inband.average > p.average - 0.1 and inband.scatter_db > p.scatter_db  # narrower band: fewer independent samples
    assert powermeter.power(x, fs, offset=-300e3, bw=20e3).average < p.average - 50
    for bad in ({"bw": 0.0}, {"bw": 2e6}, {"aperture": 10.0}):
        with pytest.raises(ValueError):
            powermeter.power(x, fs, **bad)


def test_poi_follows_the_window_and_the_overlap():
    from pyspecan.measure import poi
    fs, n = 1e6, 1024
    # no overlap, a rectangular window: a burst split between two frames reads half in each, so it takes 2 * 0.891 frames to be within 1 dB
    assert poi.min_duration(fs, n, 0.0, "rect", 1.0) * fs == pytest.approx(2 * 0.891 * n, rel=0.01)
    ds = [poi.min_duration(fs, n, ov, "blackman", 1.0) for ov in (0.0, 0.5, 0.75, 0.9)]
    assert ds == sorted(ds, reverse=True) and ds[-1] < ds[0] * 0.5          # more overlap, shorter bursts seen
    assert poi.min_duration(fs, n, 0.5, "blackman", 3.0) < poi.min_duration(fs, n, 0.5, "blackman", 0.5)   # a looser accuracy sees shorter
    assert poi.frame_rate(fs, n, 0.5) == pytest.approx(fs / 512)
    for bad in ({"overlap": 1.0}, {"tol_db": 0.0}):
        with pytest.raises(ValueError):
            poi.min_duration(fs, n, **({"overlap": 0.5, "tol_db": 1.0} | bad))


def test_logic_digitizes_with_hysteresis_and_finds_the_bit_time():
    from pyspecan.measure import logic
    rng = np.random.default_rng(2)
    env = np.repeat([1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 1.0] * 4, 40) + 0.08 * rng.standard_normal(1600)
    base, top, lo, hi = logic.thresholds(env, 0.14)
    assert base == pytest.approx(0.0, abs=0.1) and top == pytest.approx(1.0, abs=0.1) and lo < 0.5 < hi
    d = logic.digitize(env, lo, hi)
    assert (d == (np.repeat([1, 0, 1, 1, 0, 0, 0, 1, 0, 1] * 4, 40) == 1)).all()          # noise on the edges did not chatter
    start, length, value = logic.runs(d)
    assert length.sum() == len(d) and list(value[:3]) == [True, False, True]
    assert logic.bit_time(length[1:-1]) == pytest.approx(40.0, rel=0.01)
    assert logic.bit_time(np.array([40, 80])) is None and logic.bit_time(np.array([40.0, 97.0, 61.0, 133.0, 17.0])) is None
    assert logic.digitize(np.array([0.5, 0.5, 0.5]), 0.4, 0.6, start=True).all()           # never crossing: the start state holds
    with pytest.raises(ValueError):
        logic.uart(d, 1.0)
    with pytest.raises(ValueError):
        logic.uart(d, 40.0, parity="mark")


def test_scope_measurements_of_a_square_a_sine_and_a_flat_line():
    from pyspecan.measure import scopemeas
    fs = 1e6
    t = np.arange(10_000) / fs
    sq = np.where((t * 20e3) % 1.0 < 0.25, 1.0, -1.0)
    m = scopemeas.measure(sq, fs)
    assert m.pp == 2.0 and m.frequency == pytest.approx(20e3, rel=0.01) and m.duty == pytest.approx(0.25, abs=0.02)
    assert m.low == pytest.approx(-1.0, abs=0.05) and m.high == pytest.approx(1.0, abs=0.05) and m.overshoot == pytest.approx(0.0, abs=0.01)
    sine = scopemeas.measure(np.sin(2 * np.pi * 5e3 * t), fs)
    assert sine.rms == pytest.approx(1 / np.sqrt(2), rel=0.01) and sine.frequency == pytest.approx(5e3, rel=0.01) and sine.duty == pytest.approx(0.5, abs=0.02)
    flat = scopemeas.measure(np.full(100, 0.5), fs)
    assert flat.pp == 0.0 and flat.period is None and flat.rise is None and flat.mean == 0.5
    ring = np.where(t * 20e3 % 1.0 < 0.5, 1.0, 0.0)
    ring[np.arange(len(ring)) % 50 == 0] = 1.3     # a spike on each period: overshoot of the high level
    assert scopemeas.measure(ring, fs).overshoot > 0.2
    with pytest.raises(ValueError):
        scopemeas.measure(np.zeros(3), fs)


def test_framed_fft_is_the_windowed_centered_fft_of_the_frames_at_the_starts():
    from pyspecan.utils import fft
    rng = np.random.default_rng(3)
    x = (rng.standard_normal(1000) + 1j * rng.standard_normal(1000)).astype(np.complex64)
    w = np.hanning(64).astype(np.float32)
    starts = np.array([0, 10, 500])
    got = fft.framed(x, starts, 64, w)
    want = np.stack([np.fft.fftshift(np.fft.fft(x[s:s + 64] * w)) for s in starts])
    assert got.dtype == np.complex64 and np.allclose(got, want, atol=1e-4)
    assert np.allclose(fft.spectra(x[:128].reshape(2, 64), center=False), np.fft.fft(x[:128].reshape(2, 64), axis=1), atol=1e-4)
    assert fft.framed(x, np.array([], dtype=int), 64, w).shape == (0, 64)


def test_network_delay_transfer_calibration_and_time_domain():
    from pyspecan.measure import network as nw
    rng = np.random.default_rng(5)
    fs, n = 20e6, 1 << 15
    tx = nw.chirp(n, -8e6, 8e6, fs)
    assert len(tx) == n and np.abs(tx[n // 2]) == pytest.approx(1.0, abs=1e-3) and np.abs(tx[0]) < 0.05
    for bad in ((8, -1e6, 1e6), (n, -1e6, 11e6)):
        with pytest.raises(ValueError):
            nw.chirp(bad[0], bad[1], bad[2], fs)
    f = np.fft.fftfreq(n, 1 / fs)
    rx = np.fft.ifft(np.fft.fft(tx) * np.exp(-2j * np.pi * f * 7.3 / fs)) + 0.001 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    d, peak = nw.delay(tx, rx, fs)
    assert d * fs == pytest.approx(7.3, abs=0.1) and peak > 0.9               # the latency of a link, to a tenth of a sample
    # a one pole low pass: the response and the coherence where it was measured
    h = 1 / (1 + 1j * f / 6e6)
    rx2 = np.fft.ifft(np.fft.fft(tx) * h) + 0.001 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    t = nw.transfer(tx, rx2, fs, 1024)
    i = int(np.argmin(np.abs(t.freq - 3e6)))
    assert abs(t.h[i]) == pytest.approx(abs(1 / (1 + 0.5j)), rel=0.02) and t.coherence[i] > 0.99
    assert t.coherence[int(np.argmin(np.abs(t.freq - 9.5e6)))] < 0.5 and t.group_delay().shape == t.freq.shape       # outside the band swept
    with pytest.raises(ValueError):
        nw.transfer(tx[:100], rx2[:100], fs, 1024)
    # one port calibration: the three standards and a device through an error network
    e00, e11, tr = 0.1 + 0.05j, 0.2 - 0.1j, 0.8 * np.exp(0.3j)
    raw = lambda g: e00 + tr * g / (1 - e11 * g)
    for g in (0.3 + 0.2j, -0.5j, 0.0):
        assert nw.calibrate(raw(g), raw(-1.0), raw(1.0), raw(0.0)) == pytest.approx(g, abs=1e-12)
    assert nw.calibrate(raw(-1.0), raw(-1.0), raw(1.0), raw(0.0)) == pytest.approx(-1.0)
    # a reflection of 0.4 from 2 m of line at velocity factor 0.66, seen through a 400 MHz sweep
    freq = np.linspace(0, 400e6, 401)
    tau = 2 * 2.0 / (0.66 * nw.C)
    td = nw.time_domain(freq, 0.4 * np.exp(-2j * np.pi * freq * tau), 0.66)
    hits = nw.reflections(td, 0.2)
    assert len(hits) == 1 and hits[0][0] == pytest.approx(2.0, abs=td.resolution / 4) and hits[0][1] == pytest.approx(0.4, abs=0.03)
    assert td.resolution == pytest.approx(0.66 * nw.C / (2 * 401 * 1e6), rel=0.01)
    for bad in (freq[:4], ):
        with pytest.raises(ValueError):
            nw.time_domain(bad, np.ones(len(bad)))
    with pytest.raises(ValueError):
        nw.time_domain(freq[::-1], np.ones(401))


def test_frame_ffts_agree_with_numpy():
    from pyspecan.utils import fft
    rng = np.random.default_rng(8)
    x = (rng.standard_normal(5000) + 1j * rng.standard_normal(5000)).astype(np.complex64)
    for n in (64, 100, 129, 1024):                     # even, not a kernel size, odd, a kernel size
        w = np.hanning(n).astype(np.float32)
        hop = n // 3 + 1
        got = fft.blocks(x, n, hop, w)
        k = (len(x) - n) // hop + 1
        want = np.stack([np.fft.fftshift(np.fft.fft(x[i * hop:i * hop + n] * w)) for i in range(k)])
        assert got.shape == want.shape and got.dtype == np.complex64 and np.abs(got - want).max() < 2e-4 * np.abs(want).max()
        assert np.allclose(fft.blocks(x, n, hop, w, center=False), np.fft.fft(x[np.arange(k)[:, None] * hop + np.arange(n)] * w, axis=1), atol=1e-3)
    assert fft.blocks(x[:10], 64, 8).shape == (0, 64)
    starts = np.array([3, 40, 90, 91])                  # not a fixed hop: gathered
    assert np.allclose(fft.framed(x, starts, 64), np.stack([np.fft.fftshift(np.fft.fft(x[s:s + 64])) for s in starts]), atol=1e-3)
    assert fft.framed(x, np.array([7]), 64).shape == (1, 64) and fft.framed(x, np.array([], dtype=int), 64).shape == (0, 64)
    assert fft.framed(x.astype(np.complex128), np.array([0, 64]), 64).dtype == np.complex128
    with pytest.raises(ValueError):
        fft.blocks(x.reshape(2, -1), 64, 8)
    w = np.hanning(64)
    want = np.mean(np.abs(fft.blocks(x, 64, 32, w)) ** 2, axis=0)
    assert np.allclose(fft.mean_power(x, 64, 32, w), want, rtol=1e-5) and not fft.mean_power(x[:10], 64, 32, w).any()
    assert np.allclose(fft.blocks(x.real, 64, 32), fft.blocks(x.real.astype(np.complex64), 64, 32)) # a real block


def test_a_levels_from_power_equal_those_from_the_spectra():
    from pyspecan.measure import units
    from pyspecan.utils import fft
    rng = np.random.default_rng(9)
    x = (rng.standard_normal(4000) + 1j * rng.standard_normal(4000)).astype(np.complex64)
    w = np.hanning(256).astype(np.float32)
    spectra, power = fft.blocks(x, 256, 128, w), fft.block_power(x, 256, 128, w)
    assert power.shape == spectra.shape and power.dtype == np.float32 and np.allclose(power, np.abs(spectra) ** 2, rtol=1e-3, atol=1e-6)
    for unit in ("dBFS", "dB/Hz", "dBm", "dBuV"):
        a = units.scale(spectra, 1e6, w, unit, -30.0, 3.0)
        b = units.scale_power(power, 1e6, w, unit, -30.0, 3.0)
        assert np.allclose(a, b, atol=2e-3)
    kept = power.copy()
    units.scale_power(power, 1e6, w, "dBFS")
    assert (power == kept).all()      # the power it was given is not touched (a stream shares it)
    with pytest.raises(ValueError):
        units.scale_power(power, 1e6, w, "nope")


def test_phase_noise_density_reads_the_carriers_phase_and_cross_drops_the_receivers_noise():
    from pyspecan.measure import phasenoise as pn
    fs, n, L = 1e6, 1 << 19, -90.0
    rng = np.random.default_rng(2)
    phi = rng.standard_normal(n) * np.sqrt(2 * 10 ** (L / 10) * fs / 2) # white phase, L(f) = -90 dBc/Hz at every offset
    x = np.exp(1j * (2 * np.pi * 123456.0 * np.arange(n) / fs + phi))
    noisy = lambda: x + 0.03 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    band = lambda d: (d.freq > 1e4) & (d.freq < 1e5)
    z, rate = pn.baseband(x, fs, 123456.0, 4e5)
    assert 4e5 <= rate < 4.1e5 and len(z) < len(x) / 2 # only the band that was asked for is kept
    clean, slips = pn.phase(z)
    d = pn.density(clean, rate, 4096)
    assert slips == 0 and 10 * np.log10(d.L[band(d)].mean()) == pytest.approx(L, abs=0.2)
    pa, pb = (pn.phase(pn.baseband(noisy(), fs, 123456.0, 4e5)[0])[0] for _ in range(2))
    single, cross = pn.density(pa, rate, 4096), pn.density(pa, rate, 4096, pb)
    expect = 10 * np.log10(10 ** (L / 10) + 10 ** (pn.floor(10 * np.log10(1 / 1.8e-3), 1e6) / 10))
    assert 10 * np.log10(single.L[band(single)].mean()) == pytest.approx(expect, abs=0.3) # the receiver's noise adds
    assert 10 * np.log10(cross.L[band(cross)].mean()) == pytest.approx(L, abs=0.3)       # and the cross spectrum drops it
    with pytest.raises(ValueError):
        pn.density(clean[:100], fs, 4096)
    with pytest.raises(ValueError):
        pn.baseband(x[:10], fs, 0.0, 1e5)

def test_iqquality_rejection_formula_and_blind_estimate():
    from pyspecan.measure import iqquality
    assert abs(iqquality.rejection(0.5, 3) - 28.2) < 0.1 and iqquality.rejection(0, 0) > 100
    rng = np.random.default_rng(2)
    s = rng.standard_normal(1 << 16) + 1j * rng.standard_normal(1 << 16)
    assert iqquality.blind(s).image_rejection_db > 35 # a perfect receiver, to the noise of the estimate

def test_loopback_reads_a_tone_in_a_capture_and_finds_the_compression_point():
    from pyspecan.measure import loopback
    fs = 1e6
    burst = loopback.tone_burst(4000, 100e3, fs, 0.2)
    rng = np.random.default_rng(1)
    cap = np.concatenate([np.zeros(500, np.complex64), burst * np.complex64(0.5 * np.exp(0.7j)), np.zeros(500, np.complex64)])
    cap = cap + 1e-3 * (rng.standard_normal(len(cap)) + 1j * rng.standard_normal(len(cap)))
    t = loopback.read_tone(cap, 100e3, fs, 0.2)
    assert t is not None and abs(abs(t.gain) - 0.5) < 0.01 and 35 < t.sinad_db < 39
    assert loopback.read_tone(1e-3 * rng.standard_normal(2000).astype(np.complex64), 100e3, fs, 0.2) is None
    level = np.arange(-60.0, 1.0, 5)
    gain = np.where(level > -20, -(level + 20) * 0.1, 0.0) + 3 # a gentle compression above -20 dB: 1 dB lost at -10
    assert loopback.compression(level, gain) == pytest.approx(-10, abs=0.5)
    assert loopback.compression(level, np.zeros_like(level)) is None

def test_network_gate_keeps_only_the_reflections_inside_it_and_windows_change_the_ringing():
    from pyspecan.measure import network
    c = 299_792_458.0
    f = np.linspace(-50e6, 50e6, 501)
    delay = lambda d: 2 * d / c
    gamma = 0.5 * np.exp(-2j * np.pi * (f - f[0]) * delay(30)) + 0.3 * np.exp(-2j * np.pi * (f - f[0]) * delay(90))
    both = network.reflections(network.time_domain(f, gamma, 1.0, zeros=16), 0.1)
    assert [round(d) for d, _ in both] == [30, 90]
    gated = network.gate(f, gamma, 1.0, 0.0, 60.0)
    kept = network.reflections(network.time_domain(f, gated, 1.0, zeros=16), 0.1)
    assert [round(d) for d, _ in kept] == [30] and kept[0][1] == pytest.approx(0.5, abs=0.05)
    assert np.mean(np.abs(gated[50:-50])) == pytest.approx(0.5, abs=0.05) # the response of the one inside
    far = network.gate(f, gamma, 1.0, 60.0, 120.0)
    assert [round(d) for d, _ in network.reflections(network.time_domain(f, far, 1.0, zeros=16), 0.1)] == [90]
    with pytest.raises(ValueError):
        network.gate(f, gamma, 1.0, 10.0, 5.0)
    one = 0.5 * np.exp(-2j * np.pi * (f - f[0]) * delay(30))
    def ring(w):
        td = network.time_domain(f, one, 1.0, zeros=16, window=w)
        m = np.abs(td.impulse)
        return float(m[np.abs(td.distance - 30) > 9].max() / m.max()) # the skirts well away from the peak
    assert ring("none") > ring("blackman")

def test_spectral_kurtosis_is_zero_for_noise_minus_one_for_a_tone_and_large_for_bursts():
    from pyspecan.measure import kurtosis
    rng = np.random.default_rng(3)
    m, bins = 400, 3
    noise = np.abs(rng.standard_normal((m, bins)) + 1j * rng.standard_normal((m, bins))) ** 2
    p = noise.copy()
    p[:, 1] = 1.0 # a steady tone
    p[:, 2] = np.where(rng.random(m) < 0.05, 50.0, 0.1) # on 5 % of the frames
    sk = kurtosis.spectral_kurtosis(p.sum(axis=0), (p * p).sum(axis=0), m)
    assert abs(sk[0]) < 4 * kurtosis.noise_sigma(m) and sk[1] == pytest.approx(-1.0, abs=0.01) and sk[2] > 5
    with pytest.raises(ValueError):
        kurtosis.spectral_kurtosis(p[0], p[0], 2)

def test_crossdelay_finds_a_fractional_delay_and_the_angle():
    from pyspecan.measure import crossdelay
    rng = np.random.default_rng(4)
    n = 4096
    a = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    f = np.fft.fftfreq(n)
    b = np.fft.ifft(np.fft.fft(a) * np.exp(-2j * np.pi * f * 3.4)) + 0.3 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    for phat in (True, False):
        lags, r = crossdelay.correlation(a, b, phat, 8)
        lag, height, ratio = crossdelay.peak(lags, r, 32)
        assert lag == pytest.approx(3.4, abs=0.14) and ratio > 10
    lags, r = crossdelay.correlation(a, rng.standard_normal(n) + 1j * rng.standard_normal(n))
    assert crossdelay.peak(lags, r)[2] < 8 # nothing in common
    assert crossdelay.angle(1e-6, 600.0) == pytest.approx(30.0, abs=0.1) and crossdelay.angle(1e-5, 600.0) is None
    with pytest.raises(ValueError):
        crossdelay.correlation(a[:8], b[:8])


# --- triggers, density, settling, multicarrier ACLR --- #
def test_qualify_keeps_the_runs_that_last_and_carries_a_run_over_blocks():
    hit = np.array([1, 0, 1, 1, 0, 1, 1, 1], dtype=bool)
    keep, run = m.trigger.qualify(hit, 2)
    assert keep.tolist() == [False, False, True, True, False, True, True, True] and run == 3
    keep, run = m.trigger.qualify(np.array([1, 0, 0], dtype=bool), 3, carry=2) # the run began in the block before
    assert keep.tolist() == [True, False, False] and run == 0
    keep, run = m.trigger.qualify(np.array([1, 1], dtype=bool), 5, carry=1) # not there yet: held back, the run goes on
    assert not keep.any() and run == 3
    assert m.trigger.qualify(hit, 1)[0].tolist() == hit.tolist()

def test_periodic_starts_carry_the_wait_over_blocks():
    s, wait = m.trigger.periodic_starts(1000, 100, 300)
    assert s.tolist() == [0, 300, 600, 900] and wait == 200
    s, wait = m.trigger.periodic_starts(1000, 100, 300, 200)
    assert s.tolist() == [200, 500, 800] and wait == 100
    s, wait = m.trigger.periodic_starts(50, 100, 300) # a block too short for a frame
    assert not len(s)
    with pytest.raises(ValueError):
        m.trigger.periodic_starts(100, 10, 0)

def test_edge_hits_rising_falling_and_the_frame_before_the_block():
    level = np.array([-70, -70, -30, -30, -70.0])
    hit, last = m.trigger.edge_hits(level, -50.0, "rising")
    assert hit.tolist() == [False, False, True, False, False] and last is False
    assert m.trigger.edge_hits(level, -50.0, "falling")[0].tolist() == [False, False, False, False, True]
    assert m.trigger.edge_hits(level, -50.0, "either")[0].sum() == 2
    assert m.trigger.edge_hits(level[:2], -50.0, "rising", last=False)[0].sum() == 0
    assert m.trigger.edge_hits(np.array([-30.0]), -50.0, "rising", last=False)[0].tolist() == [True] # the block's first frame crosses

def test_density_counts_the_frames_through_a_box_including_lines_between_bins():
    freqs = np.arange(5) * 10.0
    rows = np.array([[-90, -90, -30, -90, -90],   # a tone in the box
                     [-90, -90, -90, -90, -90],   # under it
                     [-10, -10, -10, -10, -10],   # over it
                     [-90, -90, -90, 0, 0]], float) # a steep edge from under the box to over it, between the two bins
    share, hit = m.density.density(rows, freqs, 10.0, 30.0, -50.0, -20.0)
    assert hit.tolist() == [True, False, False, True] and share == 0.5
    assert m.density.density(rows[:0], freqs, 0, 40, -50, -20)[0] == 0.0
    with pytest.raises(ValueError):
        m.density.passes(rows, freqs, 30.0, 10.0, -50.0, -20.0)

def test_settling_time_of_a_frequency_step_and_a_phase():
    fs, tau = 1000.0, 20.0
    k = np.arange(2000)
    f = np.where(k < 200, 0.0, 100.0 * (1 - np.exp(-(k - 200) / tau)))
    r = m.settling.frequency(f, fs, 5.0)
    assert r is not None and r.start == 202 and r.final == pytest.approx(100.0, abs=0.01)
    assert r.time == pytest.approx(tau * np.log(20) / fs, abs=0.005) and r.overshoot == 0.0 # 3.0 tau
    assert m.settling.frequency(np.zeros(1000), fs, 5.0) is None # no step to time
    ramp = np.linspace(0, 100, 1000)
    assert m.settling.frequency(ramp, fs, 1.0).time is None # still moving at the end: never settles
    x = np.exp(2j * np.pi * np.cumsum(f) / fs)
    t, worst = m.settling.phase(x, fs, 5.0, 200)
    assert t is not None and t > r.time and worst > 5.0
    with pytest.raises(ValueError):
        m.settling.frequency(f, fs, 0.0)

def test_aclr_reads_the_adjacent_channel_against_all_the_carriers():
    freqs = np.arange(-2000, 2000, 1.0)
    dens = np.full(len(freqs), 1e-12)
    for c in (-300, 0, 300):
        dens[np.abs(freqs - c) <= 50] = 1e-3        # three carriers of 100 Hz
    dens[np.abs(freqs - 600) <= 50] = 1e-5          # the adjacent channel, 20 dB under one carrier
    powers, total, lower, upper = channel.aclr(dens, freqs, 0.0, 100.0, 3, 300.0, [300.0])
    assert len(powers) == 3 and total == pytest.approx(3 * powers[0])
    assert upper[0] == pytest.approx(10 * np.log10(1e-5 / (3e-3)), abs=0.2) # against the three together
    assert lower[0] < -90 # nothing below the outermost carrier
    main, lo1, up1 = channel.acpr(dens, freqs, 0.0, 100.0, [600.0]) # one carrier is what acpr reads
    powers1, total1, lo2, up2 = channel.aclr(dens, freqs, 0.0, 100.0, 1, 100.0, [600.0])
    assert total1 == main and up2.tolist() == up1.tolist() and lo2.tolist() == lo1.tolist()


def _two_channels(angle_deg, spacing, cf=1e9, offset_deg=0.0, n=1024, fs=1e6, frames=8, tones=(100,), seed=0):
    """Spectra of two receivers hearing tones from `angle_deg`: the second delayed by the path, with a phase of its own"""
    rng = np.random.default_rng(seed)
    t = np.arange(n * frames)
    a = sum(0.1 * np.exp(2j * np.pi * k / n * t) for k in tones) + 1e-3 * (rng.standard_normal(n * frames) + 1j * rng.standard_normal(n * frames))
    b = np.zeros_like(a)
    for k in tones:
        f = cf + (k if k < n // 2 else k - n) * fs / n
        phi = 2 * np.pi * f * spacing * np.sin(np.radians(angle_deg)) / m.bearing.C
        b += 0.1 * np.exp(2j * np.pi * k / n * t) * np.exp(-1j * phi) * np.exp(1j * np.radians(offset_deg))
    b += 1e-3 * (rng.standard_normal(n * frames) + 1j * rng.standard_normal(n * frames))
    w = windows.window("hanning", n)
    spec = lambda x: np.fft.fftshift(np.fft.fft(x.reshape(frames, n) * w), axes=-1)  # noqa: E731
    freqs = cf + (np.arange(n) - n // 2) * fs / n
    return m.bearing.cross_spectrum(spec(a), spec(b), freqs)

@pytest.mark.parametrize("angle", [-60.0, -12.5, 0.0, 33.0, 70.0])
def test_bearing_finds_the_angle_a_tone_comes_from(angle):
    c = _two_channels(angle, 0.14) # half a wavelength at 1 GHz
    sel = m.bearing.in_signal(c, 10.0)
    assert 0 < sel.sum() < 20 # the tone's bins, not the noise
    angles = np.arange(-90, 90.5, 0.5)
    p = m.bearing.pattern(c.select(sel), 0.14, angles)
    ang, width = m.bearing.peak(angles, p)
    assert ang == pytest.approx(angle, abs=1.5) and 20 < width < 90
    assert c.select(sel).coherence() > 0.9

def test_bearing_calibration_takes_out_the_receivers_own_phase():
    angles = np.arange(-90, 90.5, 0.5)
    off = _two_channels(0.0, 0.14, offset_deg=40.0) # straight ahead, but the second receiver is 40 degrees ahead
    sub = off.select(m.bearing.in_signal(off, 10.0))
    wrong, _ = m.bearing.peak(angles, m.bearing.pattern(sub, 0.14, angles))
    assert abs(wrong) > 10
    psi = m.bearing.calibrate(sub, 0.14, 0.0)
    assert np.degrees(psi) == pytest.approx(40.0, abs=1.0)
    other = _two_channels(25.0, 0.14, offset_deg=40.0, seed=3)
    sub = other.select(m.bearing.in_signal(other, 10.0))
    ang, _ = m.bearing.peak(angles, m.bearing.pattern(sub, 0.14, angles, psi))
    assert ang == pytest.approx(25.0, abs=1.5)

def test_bearing_is_ambiguous_over_half_a_wavelength():
    assert not m.bearing.ambiguous(1e9, 0.14) and m.bearing.ambiguous(1e9, 0.5)
    c = _two_channels(20.0, 0.6) # two wavelengths: many angles fit the phase
    sub = c.select(m.bearing.in_signal(c, 10.0))
    angles = np.arange(-90, 90.5, 0.5)
    p = m.bearing.pattern(sub, 0.6, angles)
    assert (p > 0.9 * p.max()).sum() > 4 # not one peak but a comb of them
    with pytest.raises(ValueError):
        m.bearing.pattern(sub, 0.0, angles)
    with pytest.raises(ValueError):
        m.bearing.cross_spectrum(np.zeros((2, 8)), np.zeros((2, 9)), np.zeros(8))
