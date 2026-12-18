"""A receiver's IQ imbalance and an impulsive signal among steady ones: IQ Quality and Spectral Kurtosis

    python examples/quality.py

A tone at 200 kHz through a receiver with a 1 dB gain and 3 degree phase error between I and Q: IQ Quality measures the
image it leaves at -200 kHz and the rejection (24 dB here). Then a steady tone at 100 kHz and a pulsed one at
300 kHz (on for 2 ms in every 20.3): Spectral Kurtosis is the kurtosis of each bin's power over time, about -1 for the
steady tone and large where the signal comes in bursts, so the pulsed tone shows at the bins a PSD would rank below the
steady one.
"""
import numpy as np

from pyspecan.plots import PlotSet, Source

FS = 1e6
N = 1 << 17

class Block:
    """A capture block handed to the plots as the Model would"""
    def __init__(self, samples):
        self.samples = samples
    def get_fs(self): return float(FS)
    def get_cf(self): return 0.0
    def get_nfft(self): return 1024
    def get_overlap(self): return 0.5

def noise(rng, scale=1e-4):
    return scale * (rng.standard_normal(N) + 1j * rng.standard_normal(N))

def run(samples, name, **settings):
    model = Block(samples.astype(np.complex64))
    source = Source(model)
    plots = PlotSet(source)
    pid = plots.add(name)
    for key, value in settings.items():
        plots.set(pid, key, value)
    source.tick()
    return plots.update()[pid]

def main():
    rng = np.random.default_rng(1)
    t = np.arange(N) / FS
    tone = np.exp(2j * np.pi * 200e3 * t)
    skew = 10 ** (0.5 / 20) # +-0.5 dB: a 1 dB difference between the branches
    phi = np.deg2rad(3.0)
    x = skew * tone.real + 1j * (tone.imag * np.cos(phi) + tone.real * np.sin(phi)) / skew
    frame = run(x + noise(rng), "IQ Quality")
    readout = dict(frame.readout)
    print("IQ quality:", ", ".join(f"{k} {v}" for k, v in readout.items()))
    rejection = float(next(v for k, v in readout.items() if "ejection" in k).split()[0])
    assert 22 < rejection < 26

    pulsed = np.exp(2j * np.pi * 300e3 * t) * ((t * 1e3) % 20.3 < 2.0) # on for about a tenth of the time, in a few frames of every twenty
    frame = run(np.exp(2j * np.pi * 100e3 * t) + 0.5 * pulsed + noise(rng), "Spectral Kurtosis")
    trace = frame.axes[1].traces[0] # the second axis is the kurtosis (the first the spectrum)
    at = lambda f: float(trace.y[np.argmin(np.abs(trace.x - f))])
    print(f"kurtosis at 100 kHz (steady): {at(100e3):.1f}, at 300 kHz (pulsed): {at(300e3):.1f}")
    assert at(100e3) < 0 < at(300e3)

if __name__ == "__main__":
    main()
