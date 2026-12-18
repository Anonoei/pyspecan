# Plots and measurements

Every view lists the plots it can draw, grouped by category ("+ Add plot" in the web view and tkGUI, `types` in the
console). Pointing at one (or at a plot's name, or its grip in tkGUI; `about <type>` in the console) says what data it
uses and what it does to it, what it shows, what to use it for, and roughly what it costs to run (in PSDs, see
[Performance](performance.md)). The web view and tkGUI draw them all, 3D included (the `camera` setting of a 3D plot picks where it is
looked at from; drag to turn it, double click to go back to the camera); the console draws all but 3D.

Every plot, by the category pickers list it under (*italic*: with RPPS, see [DSP plots](dsp.md)):

| Category | Plots |
|---|---|
| Spectrum | PSD, Persistence, FFT, Sweep, Dual Gain, Cross Spectrum, Cepstrum, Spur Finder, Spectral Kurtosis |
| Time-frequency | Spectrogram, RT Spectrogram, Sweep Spectrogram, 3D Spectrogram, Surface Spectrogram, Scalogram, Spectrogram Slices, Delta Spectrogram, Decay Spectrogram, Occupancy Map, Peak Track, Floor Trend, Modulation Map |
| Time domain | IQ, IQ 3D, PMF, Phasor, IQ Density, Scope, Autocorrelation |
| Measurements | CCDF, Power vs Time, Occupancy, Marker Trend, Phase Noise, Zero Span, Pulse, Noise Figure, Frequency Stability, Frequency Counter, Power Meter, Lock-in, Logic, Network, Loopback, Cross Delay, Bearing, IQ Quality, Channel Occupancy, EMI Scan |
| Analog demodulation | Frequency vs Time, *Analog Demod* |
| Digital demodulation | *Constellation*, *Vector Diagram*, *Constellation Density*, *3D Constellation*, *Eye Diagram*, *Symbol Table* |
| Modulation quality | *Error Vector*, *Error Vector Spectrum* |
| Channel and signal analysis | *Network Analyzer*, *Impulse Response*, *Cyclic Spectrum*, *Waveform ID*, *Hopping*, *Bursts* |
| Decoding | *Signal Profile*, *Frame Raster*, *Decode* |

Where a plot averages spectra (frames into a row, a block's frames into the trace markers read) it averages **power** and shows
the result in dB. Averaging the dB values instead would read noise about 2.5 dB low. Two plots are exceptions: Cepstrum works on the
mean log spectrum by definition, and Spur Finder averages a block in dB so that one frame still holding a line from the block
before does not make it count as there.

## Spectrum

- PSD: four analyzer traces, each clear/write, average, max hold, min hold, view or blank, a marker trace, detector, a
  stored reference trace and trace math ("store ref" and the `math` setting, live - ref on its own axis), and a gate
  (`trig_mode` gated, see [below](#gated-spectrum-and-marker-trend)). With a live radio and a sweep time of 0.4 s or more (the
  block is as long as the FFT size and `max_fft` allow), the clear/write traces are painted from the left as the block arrives.
- Persistence, FFT, and Cepstrum ([below](#cepstrum-and-modulation)). Persistence draws a column a bin up to 1024 (each
  the strongest of its bins); **Width** sets another number.
- With a live radio, Sweep: a span wider than the sample rate. The radio is stepped across `start` to `stop`, the
  middle 80% of each step kept and joined into one trace with the PSD's traces and markers, then tuned back. Heavy:
  raise its "Update every" to keep the rest of a layout live. With other plots in the layout a sweep is taken in turns: **Steps a turn** (default: as many as take about 0.3 s) steps, then the other plots draw the next
  block, then the sweep's next turn, and the sweep's frame comes when its last turn is done. **Alternate** (on) makes it one turn
  on every other block; alone, or while playback is stopped, turn follows turn until it is done. On a radio with a receive channel that tunes on its own (`Sweep on`: auto), the sweep
  runs on that channel (its own connector: it needs an antenna too), a turn on every block, and the streaming channel is never retuned. The readout says how far it has got (`Progress`, 23/79 steps), and a Sweep draws the
  steps measured so far over its last trace.
- With a live radio, **Sweep Spectrogram** (Time-frequency): a waterfall of sweeps, one row a sweep (the same `start`, `stop`,
  `frames` and `segments` as Sweep), newest on top, so a band wider than the sample rate is watched over time (the whole of
  170 to 800 MHz, for instance: `--plot "sweep spectrogram start=170M stop=800M"`). The row's bins are resampled to `cols` cells,
  the strongest bin of each, and a gap between segments is the floor. A row takes as long as the sweep does, retune settling
  included, and the time axis is the clock's. Colors, History and fit levels are the Spectrogram's. A redraw of the same block
  does not sweep again.
- **Two channels together** (`--pair N`, or *Second channel* in the Radio controls: a radio with two receive channels such as
  the B210; every other plot shows the first). Dual Gain and Cross Spectrum compare them and say so when there is no second
  channel. **Dual Gain**: the first channel at a high gain, the second at a low one, put on one scale by the gain difference
  and merged: the low gain trace where it is over its own floor by *Margin* (the high gain channel may be overloaded there),
  the high gain trace elsewhere, so the dynamic range is both gains'. A bin where they differ by more than *Tolerance* is shaded
  red: the receiver's own overload product, not a signal. **Cross Spectrum**: split one signal to both inputs; the cross spectrum
  of the channels averaged over *Averages* frames has a floor about 5 log10(n) dB under a single channel's, since each receiver's
  noise is its own and averages away, with the coherence (1: both receive it, 0: only noise) and phase under it.
- **Segments**: Sweep takes `segments` instead of one range, `start-stop[:rbw[:frames]]` joined by `;`, each with the
  resolution bandwidth and the frames averaged it names: `150k-30M:9k;30M-1G:120k:8;1G-3G:1M`. The gaps are not measured
  (the line is drawn across them), markers and the channel measurements work on the uneven grid, and a power unit's
  per Hz readings need one RBW (use a density unit with different ones).

## Cepstrum and modulation

Cepstrum (a Spectrum plot) has two modes. The **cepstrum** is the spectrum of the log spectrum: harmonics of one fundamental, and an echo's ripple, are
a peak at the quefrency of their spacing's reciprocal (an echo 50 us late gives a peak at 50 us and a 20 kHz ripple), and the readout lists
the strongest with the frequency spacing each is. The **modulation** mode is the spectrum of the power envelope (in `band_center` and
`band_width`, or all of it): a peak at each rate the level varies at, with its depth as a share of the mean power.

## Time-frequency

- **Spectrogram**, **RT Spectrogram**: frequency across, time down, level as color (the swept one shows each refresh's last frame,
  the RT one the mean of the block's overlapped frames, so nothing between refreshes is missed).
- **3D Spectrogram** (a waterfall of lines) and **Surface Spectrogram** (the same as a solid surface colored by level).
- **Scalogram**: a wavelet transform, frequency on a log axis against time, sharp in time at high frequencies and in frequency at low ones.

Seven more look at the rows of an RT Spectrogram differently:

- **Spectrogram Slices**: the image with two cuts through it, the spectrum at one time (the global `time_cursor`, back from the newest row) and the
  level at one frequency (`cut_freq`, blank for the strongest bin) against time, each marked on the plots: read a burst's level and
  length off the cuts. The **time cursor** is one setting for every plot with a time axis: Slices cuts the spectrum at it, Peak Track and Floor Trend mark it
  with a line (drag it) and read what they had then. Drag it on any of them and the others follow; blank is the newest.
- **Delta Spectrogram**: each row less the previous one, or less a stored one (`against reference`, the `store reference` action), on a
  symmetric scale: a signal that appeared is bright, one that went is dark, a steady one is neutral.
- **Decay Spectrogram**: each bin's maximum fading at `decay` dB a second (0 holds): a burst that has gone leaves a fading mark.
- **Occupancy Map**: the share of the block's frames in which each bin was over a threshold (`threshold`, or `auto`: the block's
  median plus `margin` dB), from 0 to 1: where, when and how often a band is used. (Occupancy, a Measurement, counts since the last reset.)
- **Peak Track**: the strongest few peaks of each block (`peaks`, standing out by `excursion` dB, refined by a parabola) as frequency
  against time and level against time, one color for each rank, and a table of the newest: a drifting carrier is a slanted line,
  a hopper steps.
- **Modulation Map**: a spectrogram transformed along time, so each frequency's level variation is a spectrum of its own: frequency across,
  the rate the level varies at upward, and as color how far each rate stands over what that bin's own variation would give (noise varies as much as it is strong, so a depth in percent would light every noise bin; the readout gives the depth of the strongest). A steady carrier is dark, a pulsed or AM one a spot at its rate. It reaches half
  the frame rate, which the FFT size and overlap set.
- **Floor Trend**: a low percentile of each block's spectrum (`percentile`, the floor), with its median and peak, against time, and the floor's
  drift in dB per minute: warm-up and gain drift, an AGC pumping, or an interferer lifting the floor.

**3D plots** (3D Spectrogram, Surface Spectrogram, IQ 3D, 3D Constellation) take a `camera`: `default`, `waterfall` (the classic view from
the front and above), `front` (levels across, time away), `side` (time across, levels up), `top` (a spectrogram seen from above) and
`isometric`. Choosing one turns the plot to it; dragging turns it away and a double click comes back. The 3D Spectrogram also has
three guides (Guides group): `ridge` draws each frequency's highest level over the history on the back wall, `shadow` the
frequency of each row's strongest bin against its age on the floor (a carrier's drift), and `plane` a grid of lines at a level that cuts
the waterfall, with the share of the newest row above it in the readout.

The spectrograms' colors span **Color min** to **Color max** (Level group), and a level outside them is clipped to the
darkest or brightest color. "auto" follows the ref level (max) and 10 divisions under it (min). The **fit levels**
action sets both from the history: min at the noise floor, max at the strongest peak. A change of levels colors the
history again, nothing is lost.

Beside the image, the **level scale** shows what the history holds: a histogram of its levels, each bar in the color its
level gets, the color map, and a handle at Color min and Color max. Drag a handle (a press on the scale moves the nearer
one there) to set it, the image recolors as you go; a double click sets both back to auto.

The y axis is time back from the newest row, 0 at the top. A row is the time between two refreshes (a block, or "Update
every" of them), measured on the stream. **History** is a number of rows (`256`) or the time they are to span (`10s`,
`500ms`): the rows follow the time a row takes, up to 4096, and the readout gives both.

## Time domain

IQ, IQ 3D, PMF, Phasor, IQ Density, Scope, and Autocorrelation.

The Scope is an oscilloscope: samples against time, with a trigger (auto, normal, single) and up to `overlay`
triggered sweeps from each block drawn together. `roll` mode is an untriggered strip chart that shows every sample as
a min/max envelope.

- `--plot "scope time_div=10u trig_mode=roll trig_level=0.2"` sets its initial values.
- Screens longer than one block are filled across blocks.
- `measure=1` adds a scope's automatic measurements of the newest sweep to the readout, for I and Q (or the one shown): peak to
  peak, rms, mean, maximum and minimum; frequency, period and duty from the crossings of the middle between the waveform's low
  and high levels; and the 10 to 90 % rise and fall and the overshoot. The values are the samples' own (full scale is 1): a
  radio's baseband has no volts. A waveform with fewer than two periods in the screen has no frequency.
- For faster updates, lower the samples per block and the frame interval together, e.g. `-st 20 --show 20` (about 50
  updates/s). Faster than the screen can redraw only adds lag.

Autocorrelation is |R(lag)| over the block, averaged over blocks (`decay`): a repetition makes a peak at its period,
which the readout lists with its rate (R1, R2...). An OFDM signal's cyclic prefix correlates at the useful symbol
length Tu, a preamble or frame at its period, a pulse train at its repetition interval; noise has only the spike at 0.
`span` sets the largest lag (one FFT by default, at most half the block).

## Measurements and analog demodulation

- Measurements: CCDF, Power vs Time, Occupancy, Marker Trend ([below](#gated-spectrum-and-marker-trend)), [Phase Noise](#phase-noise),
  [Zero Span](#zero-span), [Pulse](#pulse), [Noise Figure](#noise-figure), [Frequency Stability](#frequency-stability), Frequency Counter,
  Power Meter, Lock-in and Logic ([below](#frequency-counter-power-meter-lock-in-and-logic)), [Network](#network), [Loopback](#loopback), [Cross Delay](#cross-delay), [IQ Quality](#iq-quality), [Channel Occupancy](#channel-occupancy) and [EMI Scan](#emi-scan).
- Analog demodulation: Frequency vs Time (`settle_tol` and `settle_phase` read how long the frequency, and the phase, take after a step or a hop to stay within a tolerance of their final value: the settling time); with RPPS, Analog Demod (`mode` AM / FM / PM / USB / LSB against time and its
  spectrum, depth / deviation, the carrier offset, and the modulating tone and SINAD when one tone carries it).
- Digital demodulation, modulation quality, channel and signal analysis: with RPPS, see [DSP plots](dsp.md).

How far to trust a number, and a record of it, is [Verification](verification.md).

## Zero span

Zero Span is the level at one frequency (`freq`, the center when blank) against time, as an analyzer's zero span: the
block is mixed to the frequency and filtered with a Gaussian of the resolution bandwidth (`rbw`, -3 dB; a tone at the
frequency reads its true level), and its power is drawn through the detector (peak, rms, average...) in the plot's
unit, calibrated like the spectra. `sweep` is the time across the screen. The trigger is `free run` (the start of the
block), `external` (the block read after a trigger event, see below), `video` (a crossing of the detected trace, which sees the burst's envelope through the RBW) or `rf power` (the
power of the samples before the filter, whatever the frequency); the screen starts `trig_pos` percent before it, and the
level is a line to drag. With no crossing that leaves room for a screen it holds the last one and says it is waiting. The
filter takes the block's ends to settle, so an RBW so narrow it settles over more than the block says to widen it or
raise the sweep time (`-st`).

An **external trigger** is a software event: SCPI `*TRG` or `TRIGger:IMMediate`, the page's Trigger button, the console's
`trigger`, or `Controller.command("trigger")`. A radio has no trigger input pysdrlib reads, so something outside (a
script watching a pin, a lab sequencer) sends the event and the plot shows the next block read, from its first sample.
While playing that block is the next one; stopped, a trigger reads one. Until then the last screen is held and says it is
waiting.

## EMI Scan

EMI Scan is a Sweep for a pre-compliance look: it sweeps CISPR bands (blank `segments`: 150 kHz to 30 MHz on band B,
30 MHz to 1 GHz on band C/D) and in a segment `cispr` (or `cispr-a`, `-b`, `-cd`, `-e`) reads the band's **6 dB bandwidth**
(200 Hz, 9 kHz, 120 kHz, 1 MHz) through a Gaussian filter of that width instead of the FFT window's. Pick a **Limit** (CISPR 32,
FCC 15, in its unit: dBuV, or dBuV/m with an antenna factor) and its line is drawn, moved by the **Margin**. The **final**
action then takes the strongest peaks of the latest sweep (`peaks`), tunes the radio to each, listens for the **Dwell**, and
reads the peak, quasi-peak and CISPR average of the readings through the filter. Each is listed with its limit and margin,
and the quasi-peak is not given above 1 GHz, where the standard has none. The filters and the weighting are approximations of
the standard's (a Gaussian, the detectors' time constants), a front end that is not a calibrated receiver's overloads and
leaks images: use it to find and rank the problems before the lab, not to pass.

The math without a radio, on a synthetic spectrum (segments, the 6 dB filter, the detectors, the margin to a limit):

```python
--8<-- "examples/emi.py"
```

## Pulse

Pulse measures the pulses in each block: the samples' power through a short average (`average`, samples), a base and a
top level from the two most common levels of the envelope, and every pulse with both edges in the block, found at the
50% crossings. The table gives each one's start, width (50 to 50%), rise and fall (10 to 90%), period to the next, duty,
top and peak level in the plot's unit, droop (the sag from the first to the last quarter of the top) and overshoot; the
readout their means and the repetition rate and jitter. A step smaller than `min_depth` dB is not a pulse, so a steady
carrier or noise reads none. The edges are measured through the average, so keep it shorter than the rise time you want
to read (`average` 0 uses a two-thousandth of the block).

## Noise figure

Noise Figure is the Y-factor method with a noise source. Set its **Source ENR** (a number of dB, or a CSV of
`frequency, dB` points from the source's calibration sheet), connect the source, and press **cold** with it off and **hot**
with it on: each captures the noise power averaged over `average` blocks (the readout counts them; playback has to be
running). The noise figure then reads per bin as ENR / (Y - 1), with Y the hot to cold ratio, smoothed by the VBW. That is
the figure of everything the radio sees. To measure a device, capture **cal cold** and **cal hot** with the source
straight on the radio first, then put the device in line and capture cold and hot: the radio's own noise is taken out by
the second stage correction, the readout says **Device NF**, and the device's gain shows on a second axis. A change of
the window or RBW (they change the noise bandwidth) and **clear** drop the captures, and they are not part of a saved
state. Keep the source's noise well above the floor (Y over 1 dB) and the radio's gain steady between captures.

## Frequency stability

Frequency Stability follows one carrier (`freq`, the strongest tone when blank) through the block: it is mixed to the carrier,
filtered to `bw` and its phase unwrapped. The top axis is the frequency about its mean against time, with the drift in Hz/s
(a straight line through it) and the rms deviation in the readout. The lower axis is the overlapping Allan deviation of the
time error, a fraction of the carrier's frequency, against averaging time on log axes, at octave times up to a third of the
block: raise the sweep time (`-st`) for longer ones. What it measures includes the radio's own reference clock, so it reads a
source's stability only against a reference better than the source; a free-running radio's clock shows as offset and drift.

## Phase noise

Phase Noise has three methods. `spectrum` reads the noise beside the carrier from an FFT, so the window's skirt and the receiver's noise
set the floor. `phase` mixes the carrier to baseband, unwraps its phase and takes the density of that (L(f) = S_phi / 2): no skirt, so
closer offsets and lower floors, down to the receiver's own noise on the carrier, which the readout bounds (`Floor`). `cross` does it
on both channels of a pair (`--pair`) fed the same carrier from a splitter and keeps what they share: the receivers' noise is not
shared, so it averages away as 1 / sqrt(blocks) and the oscillator's is what is left (a bin under the residual comes out negative and is
drawn at its size). On a synthetic carrier of -90 dBc/Hz with 0.03 FS of receiver noise per channel, `phase` reads -87.2 (the
receiver's noise added) and `cross` -90.0. `max_offset` is the farthest offset kept; a `Phase slips` readout says the carrier is too far
under the noise for the phase to be followed. The phase methods cost about six PSDs a block. `trend` adds the integrated phase noise
of each block against time under the plot, for an oscillator that is settling or drifting.

## Frequency counter, power meter, lock-in and logic

These read a block as bench instruments do, and say what the reading is good to.

**Frequency Counter** finds the strongest tone (or the strongest between `Search from` and `Search to`) with a windowed FFT, then
refines it with the slope of its phase. The readout gives the frequency to the digits its uncertainty supports, the
statistical uncertainty (the Cramer-Rao bound of that block: it falls with the signal to noise ratio and as the block's
length to the power 3/2, so raise the sweep time, `-st`, for more digits), and the reading's spread. The radio's reference
clock cannot be seen from its own samples: give `Reference ppm` (a TCXO is a few ppm, a GPSDO 0.001) and it is added in
quadrature; blank, the readout says the reference is not stated and shows no total.

**Power Meter** reads the power in a band (`Frequency`, `Bandwidth`; the whole span by default) in a calibrated unit or dBFS:
average, the peak and minimum through the `Aperture`, the crest factor, and the average against reading. Its uncertainty is
the scatter of a noise-like signal's average (4.34 / sqrt(bandwidth x time) dB, one sigma) with the sensor's accuracy
added, from the radio's calibration when it gives one or `Accuracy` stated here. A file, a TCP stream or an uncalibrated radio
has no levels at an input: set `Cal`, or choose dBFS (a ratio to full scale). In dBm with neither, the readout says the numbers are
not calibrated.

**Lock-in** mixes the block with a reference (`Reference`; blank follows each block's strongest tone) and averages over the time
constant `Time constant` (a boxcar): the magnitude R in dBFS and the phase, with the noise bandwidth 1 / (2 tc). A signal further
from the reference than 1 / tc is rejected. It recovers a tone under the noise: each doubling of the time constant is 3 dB.

**Logic** is what a logic analyzer does with a wire, done to a keyed carrier's envelope: it is cut into ones and zeros with two
thresholds (`hysteresis` either side of the middle, so noise on an edge does not chatter), the length of every run is measured,
and the **bit time** the lengths are whole multiples of is found (or given in `bit`). `decode` reads the runs as `bits`, a
`uart` (8N1 by default; `data_bits`, `parity`, `stop`, `lsb`; idle is high, so `invert` for an inverted line) or `manchester`
(`rising_one` says which way a one goes; the bit time found is a half bit). The digital signal is drawn under the envelope with
each UART byte marked, the table lists them with their status, and the readout counts framing and parity errors. It reads what the
levels say and checks nothing above that: no checksum, no protocol. A unit is only reported when at least eight runs agree on it.

## Network

Network is a network analyzer and a time domain reflectometer on the radio's own transmitter and receiver. Each update sends one
chirp across `span` of the sample rate and receives it back: through a device between the transmit and receive ports (`S21 transfer`:
gain and delay against frequency, with the coherence that says how much of what came back is the stimulus), or off a device on a
cable through a coupler (`S11 reflection`): calibrated with a short, an open and a load (connect each standard, then choose it in
`Standard`: the next transmission is kept, and Capture takes it again; then the device and `measure`), and turned into the reflection against distance, so a peak is an impedance change that far down the
cable from the calibration plane (`vf` is the cable's velocity factor).

The band sets the resolution, `vf c / (2 B)`: a 20 MHz
radio tells reflections apart at 6 m in a cable of 0.66.

It **transmits**, so it does nothing unless the radio is started with
`--allow-tx` and its `transmit` setting is on (not saved in layouts or presets: turn it on each time); cable the transmitter to the receiver or a load, keep the amplitude and the transmit
gain low, and stay within what you are licensed for. A radio that times its transmit (`caps.timed_tx`, a USRP) sends the chirp
at a time of its clock, which is what makes the delay the same every time. `Clean transmit` (also in Loopback) has the radio calibrate
its transmitter first, where it can (a B2xx): the image and LO leakage drop, at the price of a short carrier pulse before the first sample.

`Measurement` also draws S21 as a locus in the complex plane (`S21 polar`) and S11 on a Smith chart (`S11 Smith chart`, normalised to
`z0`, with the impedance and the return loss and VSWR in the readout); the Smith chart shares the short, open and load of S11 reflection.

`Continuous` off sends the stimulus only when you press **Capture**, and every later change of `Window`, `Gate`, `Velocity factor` or `Measurement` analyses that
capture again without transmitting: for S11 choose a standard and capture it, once for each of the short, open and load, then the device. The distance
trace marks its peaks (numbered like the readout) and `Window` (hann, hamming, blackman, none) trades the width of a peak against the ringing beside it.
A **gate** (`Gate start` to `Gate stop`, metres) keeps only the reflections between those distances: the distance trace shows it as a band over the whole
response, and the Smith chart (and the impedance and return loss) is that of what is inside it, which is how a connector or a fault is measured away
from the rest of the cable.

To try it without hardware, a simulated radio on pysdrlib's air hears its own transmission: `-d sim --allow-tx --arg air=lab --arg transmit=true`
with `Capture after` at 300 ms (the sim hears the air 100 ms late). The sim transmits at a time, so the delay repeats to the sample, so the air's `delay`, `phase` and `loss_db` serve as a delayed
reflection and the S11 calibration is tested on them. Not tried against a real radio yet.

## Loopback

Loopback (Measurements) tests a radio against itself, with its transmitter cabled to its receiver through an attenuator (a tone at full
scale into a receiver can damage it). Like Network it **transmits**: only with `--allow-tx` and `Transmit` on, a tone at a time, and the transmit
gain is the radio's own control. Choose a `Test` and press **Run**; the result stays until the next run. **response** steps a tone across the
band and plots the path's gain against frequency, with the flatness; **linearity** steps the tone's level down from `Amplitude` over `Level
range` and plots the gain and the SINAD (the tone over everything else in the capture), reading the small signal gain, the sent level the gain falls 1 dB
at, and the best SINAD, which is the dynamic range of the path at that level; **image** sends one tone at `Tone offset` and reads the image
and the LO leakage in dB below it. It measures the transmitter, the cable and the receiver together, so the numbers are the path's, not
the receiver's alone. Tones close to the noise read their own noise as gain and are left out of the compression point. Try it on the
simulated radio the way Network is tried.

## Cross Delay

Cross Delay (Measurements) needs two receivers that sample at the same instants: two channels of one radio (`--pair N`, a B210 has two on one clock)
or two radios started together on a shared clock (`--device-b`). It cross-correlates their samples and draws the correlation around zero lag with its peak marked,
refined to a fraction of a sample. The readout gives the **delay** of the second after the first, the **path difference** (c times it) and, with the antenna
`Spacing`, the **angle of arrival** from broadside. `Phase transform` whitens the cross spectrum so a wideband signal gives a sharp peak; off, a narrow
signal broadens it. A peak that is not four times the rest is reported as no delay. Two radios with no common clock give a delay that wanders, and the
delay of a radio's two channels includes the difference in their cables and its own paths: measure it with one signal into both before trusting a direction.

## Bearing

Bearing (Measurements) is the direction a signal comes from, from two antennas: it needs the same two receivers as Cross Delay (`--pair N`, or
two radios on a shared clock, `--device-b`), and the `spacing` between the antennas in metres. Cross Delay finds the delay of the signal's
envelope, which a sample rate of a few MHz measures in tens of metres; Bearing uses the phase of the carrier between the two, which a
short baseline turns into an angle. The two channels' cross spectrum, averaged over the block's frames, is scanned over -90 to 90 degrees
off broadside (the line at right angles to the baseline): for each angle it is turned back by the phase that angle would give at each bin's
frequency and summed (a delay-and-sum beamformer), so the power is largest at the signal's bearing. Only the bins standing `snr` dB over the
floor are used (and, with `freq` and `bw`, only those around a frequency), so a signal is read where it is. The plot draws the power against
the angle (0 dB at the peak) with the peak marked, the last `history` scans as a waterfall under it, and the readout gives the **bearing**,
the beam's **-3 dB width**, the bins used and the **coherence** of the channels (1: both hear the same signal cleanly).

Three things limit it. The receivers have a phase of their own between them: with a signal at a known bearing (`cal_angle`, 0 is straight
ahead) press **calibrate**, which stores it as `phase_offset`; do it again after retuning or changing the gain. A spacing over half a wavelength
at the signal's frequency gives the same phase at more than one angle, and the readout says so (the pattern is a comb of peaks): at
170 to 800 MHz half a wavelength is 88 to 19 cm. Two antennas can not tell a signal in front from one behind, nor two signals on one frequency
(they make one wide peak between them); the beam is wider the shorter the baseline. With a sweep (`Sweep Spectrogram`) to find where a
signal is, tune to it and read its bearing here. A radio's two channels share a clock and an oscillator, so the phase between them holds;
two radios need a common reference as well as a common start.

## Spectral Kurtosis

Spectral Kurtosis (Spectrum) asks of every frequency bin how its power varies over the block's frames (back to back, so independent): about **0** for noise,
**-1** for a steady tone, and large where a signal comes in bursts. A pulsed or hopping signal weaker than a steady one beside it, invisible in the
spectrum, stands out here. The spectrum is drawn above; the bins over `Threshold` times the scatter noise would give (`2 / sqrt(frames)`) are shaded and
counted, and `Blocks` sets how many blocks' frames are used together. It is the numpy-only kind of estimate; pyspecan's DSP plots (Cyclic Spectrum for
the periodic structure, Eye Diagram for symbols) answer other questions.

## Spur Finder

Spur Finder (Spectrum) lists the narrow lines of a band that never leave. Each block's spectrum is searched for local maxima standing
`excursion` dB over the average of the `around` bins near them; a bin's **persistence** is the share of the blocks since the last reset it
was one in. A receiver or clock spur is a line near 100 %, a transmission that comes and goes a fraction. The table lists the lines at or
over `persistence`, strongest first, and marks them on the spectrum. Reset (or change a setting) after changing gain or frequency to see
which lines moved with it.

## IQ Quality

IQ Quality (Measurements) checks the receiver's own IQ. The **DC offset** is the mean of the block. In **blind** mode the gain and
phase imbalance come from the powers and correlation of I and Q: a perfect receiver sees noise (or a band of many signals) with I
and Q equally strong and uncorrelated, so what differs is the receiver, and the **image rejection** an imbalance of that size gives
is read from it. A single strong tone is not noise-like, so use **tone** mode for one: the image is the tone's mirror about the
centre and **LO leakage** is what sits at the centre, both in dB below the tone, marked on the spectrum. The estimates of a short
block are noisy by about the inverse square root of its length, so read the trend, not the last digit.

A receiver's I/Q imbalance and an impulsive signal among steady ones ([Spectral Kurtosis](#spectral-kurtosis)), each read from a block held in memory:

```python
--8<-- "examples/quality.py"
```

## Channel Occupancy

Channel Occupancy (Measurements) is Occupancy per channel. The band is cut into channels of `Channel width` (blank: sixteen across the
span); in every overlapped frame a channel's level is the sum of its bins' power, and its **duty cycle** is the share of frames
since the last reset that level was above the threshold (`auto`: 6 dB over the median channel of the first block, so start it on a
quiet moment or set the level). The table lists each channel's duty cycle, mean and peak level; the readout names the quietest and
busiest. A strong signal's window skirt can lift the channel next to it, so choose channels wider than the resolution.

## Gated spectrum and Marker Trend

A PSD with `trig_mode` gated takes only the FFT frames that fit while the signal is on, so a burst's spectrum is not
diluted by the time it is off, and no frame cut by a burst's edge splatters over the span. The gate opens when the
power (dBFS, smoothed over nfft / 16 samples) reaches `gate_level` ("auto": halfway between each block's floor and
peaks), `gate_delay` after it rises, for `gate_length` (blank: until it falls). Under the spectrum the block's power
against time shows the level as a line to drag and the open spans in green; the readout says how many frames went in.
A block with none leaves the traces as they were, like an analyzer waiting for its trigger.

A PSD's `trig_mode` **mask** is a frequency mask trigger: only the frames that break the `mask` (freq:level points in the
plot's unit, `mask_side` above or below it) reach the traces, so a max hold or the clear/write trace shows the event and
not the quiet between. The mask is drawn, the readout says how many of the block's frames broke it and by how much, and a
block with none leaves the traces as they were.

A PSD has three more trigger sources, the others a real-time analyzer offers. **periodic** takes a frame every `trig_period`
(a timer, carried from block to block). **edge** takes the frames where the level at `edge_freq` (the highest in
`edge_bw`) crosses `edge_level` `rising`, `falling` or `either`, the line drawn over the spectrum. **density** fires when
the share of frames passing through a box of frequency and level (`dens_freq`, `dens_bw`, `dens_lo`, `dens_hi`, in the
plot's unit) is at least, or under, `dens_pct`: the frames that pass through are what reaches the traces. `trig_min`
(**Min duration**) qualifies the mask, edge and density triggers, like an analyzer's time qualified trigger: the
condition has to hold that long, over blocks too, before its frames count, and the readout says how many did. The
gate (above) is the power trigger.

The Persistence plot reads the **density** of the same box (`dens_freq` and the others, none by default), the share
of its frames passing through it, as an analyzer reads a persistence display at a point. It also reads the **probability of intercept**: its readout gives the shortest signal caught at full level
whatever its timing (a frame has to fit inside it, so a frame and a hop), and with `poi_time` the chance for a signal of
that length. A second figure, `100% POI, 1 dB` (`poi_tol` sets the dB), is the shortest signal whose best frame reads within that
many dB of a continuous one wherever it falls, from the window and the overlap. Frames follow each other with no gap inside a block.

**Gaps.** A radio is not gapless between blocks: the `Gaps` line counts the samples the radio lost or the plot skipped to keep up since the start, and
when it saw none says whether the radio could have seen them (pysdrlib's `caps.loss_detection`).

By default a tick shows the newest block and skips what queued up; `--gapless` reads everything instead (up to half a second a tick), so no frame is skipped while the computer keeps up. If it cannot, the backlog shows as lag and the radio's own overflows as lost samples.
[Verification](verification.md#a-real-time-claim) is how to decide a claim of it.

Marker Trend is a PSD (the same traces, gate and markers) with each marker's numbers kept block by block and drawn
against time under it, one axis per unit: a level and frequency, a channel's power, ACPR in dBc, OBW in Hz, THD, a
limit's margin. Link it to a PSD to trend the markers set there, and turn its own `spectrum` off.

```python
--8<-- "examples/gated.py"
```

## Markers

Markers go on any spectrum (`+ Marker`, or `marker=<kind>` in a layout):

| Kind | What it does |
|---|---|
| point | a fixed frequency |
| peak | lands on the highest peak and stays there; **→ center** tunes the analyzer to a point, peak or counter marker and **→ ref** puts the plot's reference level at its level (console: `marker <id> act <marker> to center`); ▲ prev / ▼ next step up / down the peaks by level, ◀ left / ▶ right to the nearest peak in frequency (console: `marker <id> act <marker> next`); `track` follows the peak instead; a threshold line to drag |
| delta | the difference to another marker |
| peaks | a peak table |
| channel power, ACPR | the power in a band, and in its adjacent channels; `preset` fills in a standard's bandwidth and spacing (LTE 1.4 to 20 MHz, NR 5 to 100 MHz, Wi-Fi 20 to 160 MHz, Bluetooth, ZigBee, GSM, WCDMA, FM); `carriers` makes the main channel several carriers side by side (`spacing` apart, centered on the frequency) and reads each adjacent channel against all of them, its offset from the outermost carrier's centre (multicarrier ACLR); `filter` rrc reads the power through a root raised cosine filter of the bandwidth's rate and `rolloff` (WCDMA's preset does, at 0.22) |
| noise | the noise density at a frequency, averaged over a band of 20 bins by default, in dBm/Hz |
| counter | the strongest peak's frequency to a fraction of a bin (to 0.1 Hz), as accurate as the radio's clock is |
| OBW | occupied bandwidth, and the -x dB bandwidth |
| harmonics | dBc of each harmonic, and THD |
| TOI | third order intercept from two tones |
| sem | spectrum emission mask: a stepped limit given as offsets from a channel's edge (`0:1M:-30, 1M:5M:-45`), in dBc below the carrier's peak or absolute, with each segment's margin and a pass / fail |
| spurs | the strongest peaks outside the carrier's channel against a limit (dBc or absolute), which are over it |
| limit | `preset` picks an EMC standard's line (see [EMC limits](#emc-limits)); a line to drag, or a line through `freq:level` points (`1M:-40, 2M:-50`; the same frequency twice is a step), pass / fail with the margin, and a log of every change of verdict (`export <id> limits <file>`) |
| signals | with RPPS: every signal found, see [DSP plots](dsp.md) |

## Zooming

In the web view, drag over a frequency plot to select a band: a menu offers to zoom to it, measure it (channel power, ACPR,
occupied bandwidth), add a plot that analyzes it, select it, or tune to it. The wheel or a pinch zooms too, shift-drag pans, alt-drag
zooms a box, Backspace goes back a zoom and `0` or a double click shows the whole span. While zoomed, the strip above the plot is
the whole span with the window on it. **Drag draws** in a plot's settings makes a drag draw a marker directly instead.

Plots that are linked zoom together. The window is their `view` setting (`99.5M:100.5M`), which is not saved with a layout.

A PSD, Spectrogram or Persistence plot gets finer as you zoom. Once the window holds fewer than about 500 bins of the plot's FFT,
it is transformed again with a longer one, and the readout gives its `Zoom RBW`. On a PSD that is a trace of its own (cyan);
markers, measurements and holds still read the whole span at the plot's own RBW. A spectrogram's history is redrawn too, as far
back as the samples can be read: all of a file, and on a radio the newest 64 MB kept since the plot was zoomed (`Zoom rows` says
how many). Resolution costs time, `1 / RBW` seconds a frame at least, so a deep zoom updates more slowly and smears short bursts;
a frame is at most half a second.

The **selected** band is the `Signal freq` and `Signal BW` of the Analysis settings. The DSP plots analyze it, and Power Meter,
Zero Span and Cepstrum use it while their own band is blank.

## Resolution bandwidth

A spectrum plot's **RBW** is `auto` by default: the model's FFT size (`-n`) and the window decide it, and every plot
shares them. Give a plot an RBW (`rbw=3k`, in `--plot` or its settings) and it transforms with the power of two nearest
it for its window, whatever the others use, so a wide PSD and a narrow one can sit side by side on one capture. The
readout shows the RBW it got. The block read per tick grows to hold a frame of the biggest FFT any shown plot wants, so
a very narrow RBW at a high rate means long blocks (and slow ticks), and the plot shows nothing for the first tick or two
while a block grows to hold a frame. **VBW** is a number of bins (`vbw=5`, as before) or a bandwidth (`vbw=3k`), which
each plot turns into bins of its own FFT, so linked plots with different RBWs smooth by the same bandwidth. Plots linked
with different RBWs each find their own `auto` reference level: a power reads higher through a wider RBW.

## Noise correction

A signal near the analyzer's own noise reads high. Terminate the input, let trace 1 average, press **store noise**, remove
the terminator and turn **Noise correction** on: channel power, ACPR, OBW and the noise density subtract the stored noise
bin by bin in linear power. The drawn traces stay as measured. The readout says how far over the noise the strongest bin
is (under 3 dB the correction cannot be trusted), and a bin under the noise is held 20 dB below what was measured. The noise
is dropped when the level unit changes, and it is not part of a saved state.

## Flatness correction

A radio's band is not flat: the filters ahead of its ADC and in its decimation roll off toward the edges of the sample
rate, so a flat noise floor slopes down at both ends of the span. Terminate the input (or tune to a band with nothing in
it), let trace 1 average, and press **store flat** on a PSD: it fits a smooth response to the trace (a wide running median
ignores narrow carriers), 0 dB in the middle of the band. With **Flatness correction** on (Calibration settings, on by
default, `--no-flat_corr` to start without it) the spectrum plots have it taken out: PSD, persistence, spectrograms,
Sweep, the EMI Scan's sweep (not its final measurement), Dual Gain and Cross Spectrum.
A second store through the correction refines it; **clear flat** forgets it.

It belongs to the sample rate, radio, channel and filter (or file) it was measured through: under others it is not applied
and the readout says so. Only the shape is taken out, not noise, so the noise floor at the very edges rises with the correction,
which is held at 20 dB. The two-channel plots are not corrected (the second channel has filters of its own), and the
response is not part of a saved state.

## Detectors and CISPR weighting

The display **Detector** reduces the bins to the points drawn: peak, negative peak, sample, rms (the mean power of the
group) and average (the mean of its envelope, which reads a dB or two under rms on noise). Two trace modes weigh each
bin over time instead, as an EMC receiver does: **quasi-peak** charges towards a stronger bin and discharges when it is
weaker, so a slow pulse train reads under its peak and a steady carrier at it, and **cispr average** is the meter's
smoothing of the envelope. Their time constants are the CISPR band's (`cispr_band`: A for 9 to 150 kHz, B up to 30 MHz,
C/D above, `auto` from the center frequency) and the readout says when the plot's RBW is not the one the band measures
with (200 Hz, 9 kHz, 120 kHz). These are the detectors' time constants, not a calibrated receiver. `selftest --pulse-response`
compares them with the standard's pulse response ([Verification](verification.md)).

## Levels, units and calibration

Besides dB/Hz and dBFS, levels read in dBm, dBm/Hz, dBmV, dBuV (a voltage across 50 ohm: dBuV = dBm + 107) and dBuV/m (dBuV plus an antenna factor). The
calibrated units need to know what a level in the samples is at the antenna. A radio that has a level calibration in
pysdrlib (a level table, `set_level_calibration`, or its server's frontends file) gives it, less the gain of the chain
in front of it, and the **Cal source** setting `auto` uses it: the readout says `Cal: radio, ±0.5 dB`, and a signal over
the unit's `max_input_dbm` shows an `Overload` line. Anything else (a file, a TCP stream, a radio nobody calibrated)
uses the manual **Cal** (dBm at 0 dBFS) and **Ext gain**; set Cal source to `manual` to use them over the radio's own.

**dBuV/m** is a field strength: dBuV plus the **Antenna factor** table, a CSV of `frequency, dB` lines (`30M, 12.5`; a
header line and `#` comments are fine) that is interpolated between its points and held at its ends, with a warning in
the readout when the span goes beyond them. Choose the file in the Calibration settings (`--antenna file.csv`). pysdrlib
has no antenna factor, so this is the only place it comes from. A unit of `dBuV/m` with no table is an error, not a guess.

**Transducer** is a second table of the same kind (`--transducer cable.csv`) added to every calibrated unit: a cable's loss as
a positive number of dB, a preamp's gain as a negative one. It stacks with the antenna factor.

**Calibrating against a source:** with a power unit and a source of known level (a signal generator, a calibrated noise
or comb source) as the strongest signal, `calibrate <id> <dBm>` in the console (SCPI `CALibration:LEVEL <dBm>`, Python
`Controller.calibrate`) reads its peak as that level: it sets the manual Cal, and Cal source to manual, so the unit reads it.
Set the level at the reference plane the transducer table leaves you at.

A limit through points is a mask: it is drawn, tested between its first and last point, and its margin is the least
distance to it. The example reads a carrier and a spur in dBuV against a stepped mask, and prints the log.

```python
--8<-- "examples/limits.py"
```

## Export

Every plot can save its latest frame: its traces as CSV (one row a point: axis, trace, x, y, and z in 3D), its marker
table as CSV, all of it as JSON, or a picture.

- Web and tkGUI: "Export" in a plot's ⋯ menu, or in the inspector (web: the picture is the canvas as PNG; tkGUI:
  the figure).
- Console: `export <id> csv|table|json|txt <file>` (txt is the drawing as text).
- Python: `pyspecan.plots.export.FORMATS[what](frame)`, as [the quickstart](library.md) does.

## EMC limits

The limit marker's `preset` draws a standard's line for pre-compliance work: CISPR 32 class A and B radiated emissions
(10 m and 3 m, 30 MHz to 1 GHz, in dBuV/m), CISPR 32 class A and B conducted emissions (150 kHz to 30 MHz, quasi-peak and
average, in dBuV; the class B slope falls with the logarithm of frequency) and FCC part 15 class B at 3 m and class A at
10 m. Use the plot's unit the preset names (the marker says so otherwise: dBuV/m needs an antenna factor table, see
[Levels](#levels-units-and-calibration)), the detector it says (set the trace to quasi-peak or average), and `offset` for a
margin under the line (-6 dB, say). These are reference values: check the edition of the standard, and a measurement
here is not a calibrated receiver's. The EMI Scan's `final` action measures each strongest peak with a dwell and lists
the detectors and margin to the limit ([EMI Scan](#emi-scan)); [Verification](verification.md) is how to check a receiver
against the standard's own references and keep the record.

## Listening

`listen am|fm|nfm|usb|lsb [freq] [bandwidth] [file.wav]` demodulates the signal at `freq` (the center when `-`) through a filter
of `bandwidth` (the mode's usual: 10 kHz AM, 180 kHz FM, 12.5 kHz NFM, 2.8 kHz sideband) and plays it on the default sound
device, or writes it to a WAV file with a file name. The speakers need the optional `sounddevice` package
(`pip install "pyspecan[audio]"`, which needs PortAudio); a WAV file needs nothing. `listen off` stops. It follows the tuning,
carries filters and phases across blocks so they join without clicks, and is for monitoring: a slow gain control sets the
level (FM is scaled by its deviation instead). A frequency that leaves the span stops it and says so. Blocks arrive at the
pace the display reads them, so a source slower than real time (a file read in small steps, a busy machine) is heard in
pieces; the speaker queue drops audio rather than let the delay grow. From Python: `Controller.listen`.

## Record on trigger

`trigrec <directory> [before] [after]` in the console (SCPI `TRIGger:RECord "dir"[,before,after]`, Python
`Controller.trigger_record`) writes a SigMF file for each trigger event: the `before` seconds in memory ahead of it, and the
blocks after it until `after` seconds pass with no further event, which extend it. A trigger is a plot with its Trigger
on mask, gated or external that found its event on the block, or an external trigger event (`*TRG`). It works on any
source and records what the plots read (at the block's rate and center), written through pysdrlib's FileSink. `trigrec off`
stops it. It holds `before` seconds of samples in memory (up to 64 million samples), so a long pre-trigger at a high rate
is refused.

## Report

A **report** is the shown plots' latest frames as one HTML page that needs nothing to open or print: the instrument's
tuning, then for each plot its drawing (traces, markers, bands and images; 3D and scrolling histories are left out and
say so), readout, table and the log of its limit verdicts, with a FAIL marked. The web page's Report button downloads it
(`GET /api/report?title=...`), the console writes it with `report <file> [title]`, SCPI with `MMEMory:STORe:REPort "file"`,
and Python with `Controller.report()` (`pyspecan.plots.report` builds the page from frames). It is a snapshot of the last
frame, so stop where you want it.

## Update rate

Every plot has "Update every" (blocks): a heavy one (see [Performance](performance.md)) set to 4 renders every 4th
block and skips the blocks in between, so the rest of a layout stays live. A change while stopped still redraws it at
once.
