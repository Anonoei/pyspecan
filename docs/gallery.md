# Gallery

Taken by `python tools/screenshots.py` on synthetic captures (`tools/demo.py`: QPSK with an echo, an FM carrier, a
carrier with phase noise, two tones and their IM3 products, a bursty signal, a chirp; and for signals cut in time, TDMA
bursts, a hopper and a framed carrier); run it again to refresh them (they are in
[media/](https://github.com/Anonoei/pyspecan/tree/main/media)).

Web: PSD with found signals and a peak marker (the cursor readout over it), spectrogram, persistence, surface spectrogram
![web spectrum](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_spectrum.png)

Web: channel power, TOI and a limit line, phase noise, FM demodulation, CCDF
![web measurements](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_measurements.png)

Web: 3D waterfall, IQ 3D, a turned surface spectrogram, occupancy
![web 3d](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_3d.png)

Web: spectrogram slices, a decaying spectrogram, the occupancy map, a peak track, a delta spectrogram and a cepstrum
![web views](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_views.png)

Web: IQ quality (imbalance and image rejection), channel occupancy, floor trend, the modulation map, the spur finder and spectral kurtosis
![web quality](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_quality.png)

Web: the instruments on one capture: Frequency Counter (with its Cramer-Rao uncertainty), Power Meter, Lock-in, Frequency Stability, Phase Noise and Spectral Kurtosis
![web meters](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_meters.png)

Web: the 3D spectrogram's cameras (waterfall with the peak ridge, side, front with a level plane) and a surface spectrogram seen from above
![web cameras](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_cameras.png)

Web: a triggered scope, frequency vs time, IQ density, power vs time
![web time](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_time.png)

Web, with RPPS: the analysed signal's constellation, eye diagram and the link's response (network analyzer)
![web dsp](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_dsp.png)

Web, with RPPS: 3D constellation, error vector, impulse response (the echo at 100 µs), cyclic spectrum
![web vsa](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_vsa.png)

Web: a PSD against a stored reference (trace math: live - ref, the burst that has since stopped shows as a dip),
wavelet scalogram, and with RPPS the vector diagram and constellation density (the echo splits each point in four)
![web analysis](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_analysis.png)

Web, with RPPS, on a second capture (TDMA bursts, a frequency hopping FSK, a framed QPSK carrier): a gated PSD (the
gate open over each burst), Waveform ID, Bursts (each burst demodulated, by frame and slot), Hopping (the dwells boxed,
the visits to each channel)
![web bursts](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_bursts.png)

Web, with RPPS: Marker Trend (a channel's power and its occupied bandwidth against time), Autocorrelation (the hop
set's 30 kHz grid), Frame Raster (the framed carrier's 24 symbol unique word down the left of every 200 symbol frame),
Signal Profile
![web frames](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_frames.png)

Web: the plot picker, a plot's tooltip saying what it shows, what to use it for and what it costs
![web picker](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/web_picker.png)

tkGUI: PSD with a peak marker and occupied bandwidth, spectrogram, persistence, 3D spectrogram
![tk spectrum](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/tk_spectrum.png)

tkGUI, with RPPS: found signals, constellation, eye diagram, error vector
![tk dsp](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/tk_dsp.png)

Console: PSD and spectrogram drawn as text
![console](https://raw.githubusercontent.com/Anonoei/pyspecan/main/media/cui_spectrum.png)
