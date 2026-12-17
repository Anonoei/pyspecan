"""Measurements at the edges of what they are given: short blocks, silence, the ends of a band"""
import numpy as np
import pytest

from pyspecan.measure import counter, crossdelay, logic, network
from pyspecan.plots.freq import noise_floor


@pytest.mark.parametrize("fs", [1e6, 2e6, 4e6])
def test_a_flat_path_measures_flat_out_to_the_chirps_ends(fs):
    n = int(2e-3 * fs)
    tx = network.chirp(n, -0.4 * fs, 0.4 * fs, fs)
    tf = network.transfer(tx, 0.5 * tx, fs, 512)
    inside = np.abs(tf.freq) <= 0.4 * fs * 0.95
    assert np.max(np.abs(tf.magnitude_db[inside] - 20 * np.log10(0.5))) < 0.3


@pytest.mark.parametrize("cells", [0, 5, 50])
def test_a_gate_around_a_reflection_keeps_its_size(cells):
    f = np.linspace(-40e6, 40e6, 410)
    vf = 0.66
    cell = vf * network.C / (2 * len(f) * (f[1] - f[0]))
    g = 0.5 * np.exp(-2j * np.pi * f * 2 * cells * cell / (vf * network.C))
    kept = np.abs(network.gate(f, g, vf, 0.0, 80 * cell))
    edge = len(f) // 20
    assert np.all(np.abs(kept[edge:-edge] - 0.5) < 0.05)
    assert np.all(kept < 0.65)          # the edges of the band too: not blown up


def test_a_reflection_at_no_distance_is_listed():
    f = np.linspace(-40e6, 40e6, 410)
    td = network.time_domain(f, np.full(len(f), 0.5 + 0j))
    assert network.reflections(td, 0.3)[0][0] == 0.0


def test_the_counter_reads_the_shortest_block_it_takes():
    fs = 1e6
    for f0 in (-200e3, 100e3, 310e3):
        x = np.exp(2j * np.pi * f0 * np.arange(64) / fs).astype(np.complex64)
        assert counter.count(x, fs).freq == pytest.approx(f0, abs=2000)


def test_silence_and_nan_do_not_raise():
    lags, r = crossdelay.correlation(np.zeros(64, np.complex64), np.zeros(64, np.complex64))
    assert np.all(np.isfinite(r))
    env = np.r_[np.zeros(100), np.ones(100), np.nan]
    assert all(np.isfinite(v) for v in logic.thresholds(env))


def test_a_silent_block_held_by_a_min_hold_does_not_take_the_floor_down():
    levels = np.r_[np.full(1000, -100.0), -7.0, np.full(1000, -300.0)]
    assert noise_floor(levels) == pytest.approx(-100.0)
