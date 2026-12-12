# Plots and measurements

Every view lists the plots it can draw, grouped by category ("+ Add plot" in the web view and tkGUI, `types` in the
console). Pointing at one (or at a plot's name, or its grip in tkGUI; `about <type>` in the console) says what data it
uses and what it does to it, what it shows, what to use it for, and roughly what it costs to run (in PSDs, see
[Performance](performance.md)). The web view and tkGUI draw them all, 3D included (drag a 3D plot to turn it, double
click to reset it); the console draws all but 3D.

Every plot, by the category pickers list it under (*italic*: with RPPS, see [DSP plots](dsp.md)):

| Category | Plots |
|---|---|
| Spectrum | PSD, Persistence, FFT, Sweep, Dual Gain, Cross Spectrum |
| Time-frequency | Spectrogram, RT Spectrogram, 3D Spectrogram, Surface Spectrogram, Scalogram |
| Time domain | IQ, IQ 3D, PMF, Phasor, IQ Density, Scope, Autocorrelation |
| Measurements | CCDF, Power vs Time, Occupancy, Marker Trend, Phase Noise, Zero Span, Pulse, Noise Figure, Frequency Stability, EMI Scan |
| Analog demodulation | Frequency vs Time, *Analog Demod* |
| Digital demodulation | *Constellation*, *Vector Diagram*, *Constellation Density*, *3D Constellation*, *Eye Diagram*, *Symbol Table* |
| Modulation quality | *Error Vector*, *Error Vector Spectrum* |
| Channel and signal analysis | *Network Analyzer*, *Impulse Response*, *Cyclic Spectrum*, *Waveform ID*, *Hopping*, *Bursts* |
| Decoding | *Signal Profile*, *Frame Raster*, *Decode* |

## Spectrum

- PSD: four analyzer traces, each clear/write, average, max hold, min hold, view or blank, a marker trace, detector, a
  stored reference trace and trace math ("store ref" and the `math` setting, live - ref on its own axis), and a gate
  (`trig_mode` gated, see [below](#gated-spectrum-and-marker-trend)).
- Persistence, FFT.
- With a live radio, Sweep: a span wider than the sample rate. The radio is stepped across `start` to `stop`, the
  middle 80% of each step kept and joined into one trace with the PSD's traces and markers, then tuned back. Heavy:
  raise its "Update every" to keep the rest of a layout live.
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

## Time-frequency

Spectrogram, RT Spectrogram, 3D Spectrogram (a waterfall of lines), Surface Spectrogram (the spectrogram as a solid
surface colored by level), Scalogram (a wavelet transform: frequency on a log axis against time, sharp in time at high
frequencies, in frequency at low ones).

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
- For faster updates, lower the samples per block and the frame interval together, e.g. `-st 20 --show 20` (about 50
  updates/s). Faster than the screen can redraw only adds lag.

Autocorrelation is |R(lag)| over the block, averaged over blocks (`decay`): a repetition makes a peak at its period,
which the readout lists with its rate (R1, R2...). An OFDM signal's cyclic prefix correlates at the useful symbol
length Tu, a preamble or frame at its period, a pulse train at its repetition interval; noise has only the spike at 0.
`span` sets the largest lag (one FFT by default, at most half the block).

## Measurements and analog demodulation

- Measurements: CCDF, Power vs Time, Occupancy, Marker Trend (see below), Phase Noise (L(f) on a log offset axis,
  integrated phase noise and jitter), Zero Span, Pulse, Noise Figure and Frequency Stability (see below).
- Analog demodulation: Frequency vs Time; with RPPS, Analog Demod (`mode` AM / FM / PM / USB / LSB against time and its
  spectrum, depth / deviation, the carrier offset, and the modulating tone and SINAD when one tone carries it).
- Digital demodulation, modulation quality, channel and signal analysis: with RPPS, see [DSP plots](dsp.md).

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

An **external trigger** is a software event: SCPI `*TRG` or `TRIGger:IMMediate`, the page's Trigger button, the console's
`trigger`, or `Controller.command("trigger")`. A radio has no trigger input pysdrlib reads, so something outside (a
script watching a pin, a lab sequencer) sends the event and the plot shows the next block read, from its first sample.
While playing that block is the next one; stopped, a trigger reads one. Until then the last screen is held and says it is
waiting.

## Frequency stability

Frequency Stability follows one carrier (`freq`, the strongest tone when blank) through the block: it is mixed to the carrier,
filtered to `bw` and its phase unwrapped. The top axis is the frequency about its mean against time, with the drift in Hz/s
(a straight line through it) and the rms deviation in the readout. The lower axis is the overlapping Allan deviation of the
time error, a fraction of the carrier's frequency, against averaging time on log axes, at octave times up to a third of the
block: raise the sweep time (`-st`) for longer ones. What it measures includes the radio's own reference clock, so it reads a
source's stability only against a reference better than the source; a free-running radio's clock shows as offset and drift.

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

The Persistence plot reads the **probability of intercept**: its readout gives the shortest signal caught at full level
whatever its timing (a frame has to fit inside it, so a frame and a hop), and with `poi_time` the chance for a signal of
that length. Frames follow each other with no gap inside a block; a radio is not gapless between blocks.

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
| channel power, ACPR | the power in a band, and in its adjacent channels; `preset` fills in a standard's bandwidth and spacing (LTE 1.4 to 20 MHz, NR 5 to 100 MHz, Wi-Fi 20 to 160 MHz, Bluetooth, ZigBee, GSM, WCDMA, FM); `filter` rrc reads the power through a root raised cosine filter of the bandwidth's rate and `rolloff` (WCDMA's preset does, at 0.22) |
| noise | the noise density at a frequency, averaged over a band of 20 bins by default, in dBm/Hz |
| counter | the strongest peak's frequency to a fraction of a bin (to 0.1 Hz), as accurate as the radio's clock is |
| OBW | occupied bandwidth, and the -x dB bandwidth |
| harmonics | dBc of each harmonic, and THD |
| TOI | third order intercept from two tones |
| sem | spectrum emission mask: a stepped limit given as offsets from a channel's edge (`0:1M:-30, 1M:5M:-45`), in dBc below the carrier's peak or absolute, with each segment's margin and a pass / fail |
| spurs | the strongest peaks outside the carrier's channel against a limit (dBc or absolute), which are over it |
| limit | `preset` picks an EMC standard's line (see [EMC limits](#emc-limits)); a line to drag, or a line through `freq:level` points (`1M:-40, 2M:-50`; the same frequency twice is a step), pass / fail with the margin, and a log of every change of verdict (`export <id> limits <file>`) |
| signals | with RPPS: every signal found, see [DSP plots](dsp.md) |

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
It belongs to the sample rate, radio, channel and filter (or file) it was measured through, and is not applied to another.
A second store through the correction refines it; **clear flat** forgets it.

It belongs to the sample rate it was measured at (another rate is another filter): at another rate it is not applied and
the readout says so. Only the shape is taken out, not noise, so the noise floor at the very edges rises with the correction,
which is held at 20 dB. The two-channel plots are not corrected (the second channel has filters of its own), and the
response is not part of a saved state.

## Detectors and CISPR weighting

The display **Detector** reduces the bins to the points drawn: peak, negative peak, sample, rms (the mean power of the
group) and average (the mean of its envelope, which reads a dB or two under rms on noise). Two trace modes weigh each
bin over time instead, as an EMC receiver does: **quasi-peak** charges towards a stronger bin and discharges when it is
weaker, so a slow pulse train reads under its peak and a steady carrier at it, and **cispr average** is the meter's
smoothing of the envelope. Their time constants are the CISPR band's (`cispr_band`: A for 9 to 150 kHz, B up to 30 MHz,
C/D above, `auto` from the center frequency) and the readout says when the plot's RBW is not the one the band measures
with (200 Hz, 9 kHz, 120 kHz). These are the detectors' time constants, not a calibrated receiver: it is checked against
the standard's pulse response curves, and this is not.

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
here is not a calibrated receiver's. A scan table with a final dwell on each peak is not built: the `spurs` marker
lists the peaks over a limit.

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
