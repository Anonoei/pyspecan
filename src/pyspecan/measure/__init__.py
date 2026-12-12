"""Spectrum measurement math (numpy only, no knowledge of plots or views)

What plots and marker kinds compute their numbers with: `Averager` (trace averaging), `reduce` (detectors: peak,
sample, rms, average), `quasipeak` (CISPR quasi-peak and average weighting), `cispr` (the 6 dB measuring bandwidths and their filter), `find_peaks` / `interp`, `band_power`, `acpr`, `obw`, `xdb_bw`, `CCDF`, `trigger` (the scope's
trigger, the PSD's gate), `correlate` (autocorrelation), `counter` (a tone's frequency and its uncertainty), `lockin`, `crossdelay` (the delay between two receivers' samples, and the angle of arrival), `kurtosis` (spectral kurtosis), `loopback` (a tone sent and read back: path gain, SINAD, compression), `iqquality` (DC offset, imbalance and image rejection), `powermeter`, `phasenoise` (a carrier's phase density, and its cross form on two receivers), `poi` (the shortest burst a real-time analysis sees), `scopemeas` (a scope's automatic measurements), `network` (transfer function, delay, one-port calibration, reflections against distance), `logic` (an envelope as a digital signal and its decode), `Flatness` (a receiver's response across its band), `window` / `WindowLUT` with `enbw` and `coherent_gain`, and
units (`UNITS`, `rbw`, `scale`, dB conversions). Anything new that is math on arrays goes here, tested on its own in
`tests/test_measure.py`.
"""
from . import cispr, correction, correlate, crossdelay, dual, iqquality, kurtosis, limits, loopback, quasipeak, trigger, zerospan
from .average import Averager
from .ccdf import CCDF
from .channel import acpr, band_power, obw, xdb_bw
from .detector import reduce
from .flatness import Flatness
from .peaks import find_peaks, interp
from .units import UNITS, db_to_lin, lin_to_db, nfft_for_rbw, rbw, scale
from .windows import WindowLUT, coherent_gain, enbw, window
