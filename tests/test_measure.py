import os

import numpy as np
import pytest

from pyspecan import measure as m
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
    assert mean == pytest.approx(10*np.log10(var/FS), abs=0.15)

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
    assert half.mean() == pytest.approx(-23.0, abs=0.15)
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
    assert p.rise == pytest.approx(0.8 * 40 / fs, rel=0.15)
    assert p.fall == pytest.approx(0.8 * 40 / fs, rel=0.15)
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
    from pyspecan.measure.flatness import MAX_DB, Flatness, fit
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
    assert fit(trace - 100 * (np.abs(x) > 0.99)).min() >= -MAX_DB   # held at MAX_DB
    flat = Flatness.measure(1e6, trace)
    assert flat.at(2e6, 512) is None                   # another rate: another filter
    assert len(flat.at(1e6, 4096)) == 4096             # any FFT size
    again = Flatness.measure(1e6, trace - flat.at(1e6, n), base=flat) # a store through the correction refines it
    np.testing.assert_allclose(again.gain_db, flat.gain_db, atol=1.0)
    assert abs(again.gain_db[0] - roll[0]) < abs(flat.gain_db[0] - roll[0]) # closer to the true edge
