"""Levels in dBuV and a limit mask: a signal against a line through points, and the log of its verdicts

    python examples/limits.py

A carrier at 100 kHz (-30 dBFS) and a spur at 300 kHz (-60 dBFS), read in dBuV with the manual Cal (a full scale tone is
-10 dBm at the antenna), so the carrier reads 67 dBuV and the spur 37. The limit is a mask: 80 dBuV up to 200 kHz, then
a step down to 50 dBuV. The carrier is under the first segment and the spur under the step, so it passes; a second
block with the spur 25 dB louder (62 dBuV) breaks it.
The log keeps the change, and `export <id> limits <file>` (or the `limits` export of the web API) saves it as CSV.
"""
import numpy as np

from pyspecan.plots import PlotSet, Source
from pyspecan.plots.export import limits_csv

FS = 1e6
N = 65_536

class Block:
    """A capture block handed to the plots as the Model would"""
    def __init__(self):
        self.samples = np.zeros(0, dtype=np.complex64)
    def get_fs(self): return float(FS)
    def get_cf(self): return 0.0
    def get_nfft(self): return 4096
    def get_overlap(self): return 0.5

def block(spur_dbfs, seed):
    t = np.arange(N) / FS
    rng = np.random.default_rng(seed)
    return (10 ** (-30 / 20) * np.exp(2j * np.pi * 100e3 * t) + 10 ** (spur_dbfs / 20) * np.exp(2j * np.pi * 300e3 * t)
            + 1e-5 * (rng.standard_normal(N) + 1j * rng.standard_normal(N))).astype(np.complex64)

def main():
    model = Block()
    source = Source(model)
    plots = PlotSet(source, globals={"cal_db": -10.0, "cal_source": "manual"})
    pid = plots.add("PSD")
    for key, value in (("unit", "dBuV"), ("vbw", 0), ("window", "flattop")):
        plots.set(pid, key, value)
    plot = plots.get(pid)
    plot.markers.add("limit", points="-500k:80, 200k:80, 200k:50, 500k:50")
    verdicts = []
    for spur in (-60, -35):
        model.samples = block(spur, 0)
        source.tick()
        frame = plots.update()[pid]
        row = next(r for r in frame.table.rows if r.id == "M1")
        verdicts.append(row.cells[-1])
        print(f"spur at {spur} dBFS ->", row.cells[-1])
    assert verdicts[0].startswith("PASS") and verdicts[1].startswith("FAIL")
    assert [e[2] for e in plot.markers.log] == ["PASS", "FAIL"]
    print(limits_csv(plot.markers.log), end="")
    # the carrier reads -30 dBFS - 10 dBm = -40 dBm, which is 67 dBuV
    peak = float(np.max(plot.psd_rows(smooth=False, last=True)[0]))
    print(f"strongest bin: {peak:.1f} dBuV")
    assert abs(peak - 67) < 1.5

if __name__ == "__main__":
    main()
