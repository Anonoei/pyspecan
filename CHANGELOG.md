# Changelog

pyspecan is 0.x: a minor version may rename or remove things, and old names are not kept as aliases. Every release lists
what breaks under **Breaking**, with what to use instead. Each release is tagged `vX.Y.Z` on GitHub, and the same version
is on PyPI.

## 0.9.0 (Unreleased)

### Highlights

- Needs pysdrlib 0.10.0. `auto` gain now aims for SNR, and a radio on a server is only watched without `--claim`.
- Spectrogram color levels with a level scale and a time axis, flatness correction, and a better auto ref level.
- Gapless panning, LO offset, antenna `auto`, and starting without a radio.
- Docker images and compose files in `docker/`.

### Breaking

#### Radios
- pyspecan needs pysdrlib 0.10.0 or newer, on a pysdrlib server too.
- A radio on a pysdrlib server is only watched, not taken, unless you give `--claim` (or use the Claim control).
- A frequency the radio can't tune is refused, not moved to the nearest, at `--cf`, on a retune and in a Sweep or EMI Scan.
- `--gain auto` (**Auto gain**, the overload badge) is the least gain with about the best SNR. For the highest that
  doesn't clip, what `auto` was, use `auto-clip`.
- The radio's own gain control is `gain_mode=agc` (was `auto`).
- Bias-T is `set:bias_t` (`--option set:bias_t=on`), not `bias_t`.

#### Files and library
- Format names are pysdrlib's: `ci16`, `ci8`, `cu8` (not `ci16t`, `ci8t`, `cui8`; those file extensions are still read).
- `pyspecan.model.sink.options` is gone: `pysdrlib.options.add_device_args` and `pysdrlib.options.request`.

#### Plots
- Spectrogram Slices' `cut_time` is now the global `time_cursor` (`--time_cursor`), one time shared by Slices, Peak Track and Floor Trend, which mark it with a line you can drag and read what they had then.

### Added

#### Docker
- The release workflow pushes the image to `ghcr.io/anonoei/pyspecan` and Docker Hub (`anonoei/pyspecan`: `X.Y.Z` and `latest`, amd64 and arm64) after PyPI has the release; the `Dockerfile`'s `PYSPECAN_VERSION` build argument picks the release.

#### Radios
- A sample rate over what the radio can keep up with (`caps.max_rate` for the channels streaming) is warned of in every view and the log.
- The radio's own account of itself (clock source, reference and LO locks, temperature, transmitter calibration, from `Device.status`) beside its name in the web view, and in the console's `radio`.
- `headroom_db`: how far under the highest gain that doesn't clip the `track` gain modes stay (`--option headroom_db=3`).
- **Clean transmit** in the Network and Loopback plots: the radio calibrates its transmitter first, where it can.
- `-d none` starts without a radio, to be picked in the view; so does finding no radio when `-d` isn't given.
- `--no-local`: list and open only the radios of pysdrlib servers.
- `--lo-offset 1.5M` (the `lo_offset` control) moves the LO's leakage and DC spike off the center.
- Antenna `auto`, the new default: the best port at each frequency.
- Gain modes `track` and `track-clip` keep `auto` or `auto-clip` up to date.
- A `spectrum_inversion` control, and `antenna` as an `--option`.
- A live radio's center frequency pans without a retune or a gap where the captured band reaches it.

#### Spectra and spectrograms
- Flatness correction: a PSD's **store flat** measures the radio's response from a quiet input (`--flat_corr`), applied
  to the spectrum plots through the radio, channel and filter (or file) it was measured on.
- Spectrograms: **Color min** / **Color max** and **fit levels**, with a level scale to drag in the web and tk views.
- Spectrograms: the y axis is time, and **History** takes a time (`10s`) as well as rows.
- Sweep and EMI Scan say when a step clipped.

#### Measurements
- Sweep Spectrogram: a waterfall of sweeps across a band wider than the radio's sample rate (`start`, `stop` or `segments`, as Sweep).
- Bearing: the direction of a signal from the carrier's phase between two antennas (`--pair`, `--device-b`), as a pattern over angle and a waterfall, with a calibrate action for the receivers' own phase and a warning over half a wavelength of spacing.
- PSD triggers: periodic (a frame every period), edge (the level at a frequency crossing a level) and density (the share of frames passing through a box of frequency and level), and **Min duration** qualifies the mask, edge and density triggers (the condition has to last). Persistence reads the density of a box (`dens_freq`).
- Frequency vs Time reads the settling time of a frequency (`settle_tol`) and a phase (`settle_phase`) after a step or hop.
- The `acpr` marker takes `carriers` and `spacing`: multicarrier ACLR against the power of all the carriers.
- Frequency Counter (the strongest tone with its Cramer-Rao uncertainty and the reference's ppm), Power Meter (average, peak,
  crest, scatter and sensor accuracy in a calibrated unit) and Lock-in (R and phase at a reference, with its noise bandwidth).
- Time-frequency: Spectrogram Slices (cuts at a time and a frequency), Delta Spectrogram, Decay Spectrogram, Occupancy Map and Peak Track; the 3D Spectrogram gets a peak ridge, a peak track on the floor and a level plane.
- Plot costs in the pickers re-measured (the benchmark's medians of three runs), the plot descriptions of the 3D, Phase Noise, Occupancy and Network plots brought up to date, and the plots guide reorganised (a section each for Cepstrum, Phase noise and Network).
- 3D plots (3D Spectrogram, Surface Spectrogram, IQ 3D, 3D Constellation) take a `camera` setting: default, waterfall, front, side, top (a spectrogram seen from above) and isometric, in the web and tk views; a drag turns away from it and a double click back.
- Cepstrum (the log spectrum's periodicity: harmonic spacing, echo delay; and the modulation spectrum of the envelope). Phase Noise `trend`: the integrated noise of each block against time. Network: S21 polar and an S11 Smith chart.
- `python -m pyspecan selftest|evaluate --radio NAME [--serial S] [--max-age-days N]` adds what the radio says of itself (reference and LO locked, the age of its level calibration, its temperature since) to the report.
- `--browse`: listen for pysdrlib servers announcing themselves (pysdrlib's `Browser`, needs `pysdrlib[remote]`), so the radio list has the servers on the network as they come and go, and the web page and the tk radio list ask for it again when one does, and the console's status line says so until `radios` lists them, with no polling of the network.
- The radio's events are heard as they happen (pysdrlib's `on_event`, nothing asks the radio): a lost reference or synthesizer lock is in the status line of every view and the log until it is regained, and the sink keeps the newest events and a count of overloaded blocks (`radio_live`: `unlocked`, `overloads`, `events`).
- `--device-b`: a second radio started with the first at one instant of a shared clock (pysdrlib's `RxGroup`), so the Cross Spectrum and Phase Noise cross method work with two radios as with two channels of one. Losing the common start restarts both. Tried on two simulated radios on one air only.
- Network: `Continuous` off and a Capture action (one stimulus for each standard, then every setting re-analyses the capture), a window choice, a gate (the response of the reflections between two distances) and markers on the distance trace and the Smith chart. The readout's `Reflection` is `Reflection 1` ... numbered like the markers.
- Spectrogram Slices: the cuts are lines to drag (web). Cepstrum marks the peaks it lists.
- Loopback (Measurements): the radio's own transmitter and receiver as a self test, with a Run action and `--allow-tx`: response (gain against frequency), linearity (gain and SINAD against level, the 1 dB compression point) and image and LO leakage from a tone. Not tried on hardware.
- Cross Delay (Measurements): the delay between two receivers (a pair or `--device-b`) by cross correlation, to a fraction of a sample, as a path difference and, with the antenna spacing, an angle of arrival. The benchmark gives its pair plots a second channel, so Cross Spectrum, Dual Gain and Cross Delay can be timed.
- Spectral Kurtosis (Spectrum): the kurtosis of every bin's power over time, 0 for noise, -1 for a tone and large for bursts, with the impulsive bins shaded.
- Modulation Map (Time-frequency): frequency against the rate each frequency's level varies at, with how far it stands over the bin's own variation as color. Spur Finder (Spectrum): the lines that persist block after block, as a table and a persistence plot.
- Floor Trend (Time-frequency): each block's noise floor, median and peak against time, and the floor's drift in dB per minute.
- Channel Occupancy (Measurements): the duty cycle, mean and peak level of each channel of a plan, as a table and a plot, with the quietest and busiest channel.
- IQ Quality (Measurements): a receiver's DC offset, gain and phase imbalance and image rejection from noise (blind), or the image and LO leakage of a tone.
- Phase Noise: `phase` reads the carrier's phase against time (no window skirt: closer offsets, lower floors, with the receiver's own floor bounded in the readout) and `cross` does it on both channels of a pair, so the receivers' noise averages away. `pyspecan.measure.phasenoise`.
- Network: a network analyzer and TDR on the radio's transmitter and receiver (S21 gain and delay; S11 calibrated with a short, open and load, shown against distance). It transmits only with `--allow-tx` and its Transmit setting on; untried on hardware.
- `--gapless` (live): a tick reads everything the radio delivered instead of the newest block, so no frame is skipped while the computer keeps up; losses are counted, and Persistence's `Gaps` and the POI claim use them.
- `verify.traceability.radio(dev)`: a pysdrlib radio's reference and LO locks, level calibration age and temperature drift, and loss detection, as report facts and checks (read with getattr, so a file, a stream or a radio without a field gives less).
- The spectrum plots use pysdrlib's FFT (`pysdrlib.fft`, which needs pysdrlib 0.10) and compute each frame's power as it is transformed; the same levels, less time.
- `pyspecan.measure.network`: the calculations of a network analyzer and a TDR (stimulus, delay, transfer function and coherence, one-port calibration, reflections against distance). They need a transmitter to use on a device.
- Scope: `measure`, a scope's automatic measurements of the newest sweep (levels, frequency, duty, rise, fall, overshoot).
- Logic: a keyed carrier's envelope as a digital signal with its bit time, and a bits, UART or Manchester decode.
- Persistence: `100% POI, 1 dB` (`poi_tol`), the shortest signal whose best frame reads within that many dB, from the window and overlap.
- Persistence: a `Gaps` line, the samples lost or skipped, and whether the radio could have seen a loss.
- `pyspecan.verify` and `python -m pyspecan selftest`: self-checks of the math, checks on readings made with a known stimulus
  (level, linearity, frequency, filter bandwidth, flatness, noise floor, detector pulse response), a pass / fail / inconclusive
  rule that includes the stimulus's uncertainty, and a json / text / html report with a digest. A self-verification record, not a certificate.
  `selftest --pulse-response` compares the quasi-peak weighting with CISPR 16-1-1's pulse response: inside the tolerance in band A, 1 to 4 dB low at slow rates in B and C/D (documented, not changed); `--reference table.json` compares with the table of the standard you hold.
  `checks.poi_claim` (`measure.poi`) decides a real-time analyzer's probability of intercept claim: the analysis, the speed, and gaps it could see.

#### Running it
- `docker/`: a Dockerfile and compose files for the release and for a checkout (the Docker guide).

### Changed

#### Radios
- A radio on a server that wasn't started with `--allow-tx` can't transmit for the Network and Loopback plots: they say so, and the server guide too.

#### Display
- The grid is 10 by 10 divisions, drawn over the data (web and tk views).
- The web page calls the radios where pyspecan runs "the pyspecan server", not "this machine".

#### Measurements
- Phase Noise (phase and cross methods) decimates to the band it measures before unwrapping: about six PSDs a block, from about sixteen.

#### Recording
- A path with a format's extension (`cap.cu8`) gets SigMF metadata beside it, which keeps how the radio received.
- Record on trigger marks the trigger in the recording.
- A mirrored spectrum is put right as the radio is read, so recordings are too.

#### Tools
- The suite runs in parallel: `python -m pytest -q -n auto` (pytest-xdist, a file to a worker), about 2.5 times faster; CI and `tools/builder.py -t` do. The benchmark leaves a radio's plot out of its declared-cost check.
- `tools/benchmark.py --runs N` repeats the pass and reports the median cost (default 3).

### Fixed

#### Display
- Auto ref level could put the noise floor off screen or leave a peak above the top.
- VBW smoothing bent the ends of a trace down.
- Changing a setting or marker while stopped added copies of the last spectrogram row.

#### Radios and web view
- The web page froze when the radio stopped answering.
- A strong out-of-band signal overloading the converter went unreported behind a DDC (still so over a server).
- `--list` and the radio picker said 0 Hz for a hosted radio.
- The console's `trigrec` command always failed.

#### Standalone executable
- It had no radio drivers: no radio could be opened.

## 0.8.1 (2026-12-07)

### Upgrading

- Install rpps 0.10.1 or later for the DSP plots (the new Decode standards use its newer profiles); pysdrlib 0.8.0 is enough.

### Breaking

- `Controller.set_gain(gain, stage)` is `set_radio("gain", gain)` / `set_radio("gain:<stage>", gain)`: gain is one of the radio's controls now.

### Added

- **Decode standards** from RPPS's newer profiles: BLE coded, Bluetooth BR and EDR (channels 0-78), DECT (carriers 0-9),
  Wi-Fi 11ac / 11ax / 11be headers, 802.15.4g, Z-Wave, LoRa, Sigfox uplink, GPS L1 C/A, L1C, L2C and L5, TETRA, UMTS and cdma2000.
  A standard whose profile rpps does not have says the profile is missing. They need rpps 0.10.1.
- **Radio controls** in the web view's Radio section, tkGUI, the console (`radio [key [value]]`), SCPI (`[SENSe:]RADio:OPTion`)
  and `--gain` / `--option KEY=VALUE`: gain (`auto` finds the highest that does not clip, a fraction or `30dB`) and its stages,
  gain mode (AGC), analog filter bandwidth, reference error (ppm), clock source, bias-T, DC correction, and each of the
  radio's own settings. They are built from what pysdrlib says the radio has, work on a radio on a server for who controls it,
  and are in saved states (`savestate` / `recall`; bias-T is not recalled). The web view and the console had no gain
  control before.
- **Overload**: the web view, tkGUI and console show when the input clips (more than 1e-4 of the samples at full scale) or
  peaks above the station's maximum input, with a level meter; **Auto gain** sets the highest gain that does not clip.
- **Web view**: zoom a plot's frequency axis with the wheel or a two-finger pinch (shift or middle-drag pans, **1:1**
  resets), keyboard shortcuts (`?` lists them), a first-visit welcome card, `#plot=p2` links to a plot, unit keys in
  number fields (`2.4G`, `100k`, `5m`) with unit chips, gain sliders and a `?` help on each radio control.
- **Receive channels**: a radio with several (a USRP B210 has two) shows one at a time, chosen with `--channel N` or the Channel control (`radio channel 1`); its gain, filter, antenna, tuning and levels are that channel's.
- **Two channels together** (`--pair N` or the *Second channel* control, a radio with two receive channels like the B210): the
  second is received at the same instants and compared by two new plots. **Dual Gain** merges a high and a low gain channel into
  one trace with the dynamic range of both and shades the bins where they disagree (the receiver's own overload products).
  **Cross Spectrum** averages the channels' cross spectrum, whose floor falls about 5 log10(n) dB under a single channel's
  when one signal is split to both, with the coherence and phase.
- **`--keep SECONDS`** holds the last seconds shown; **Save last** (web) or `savebuffer` (console) writes them to SigMF, and
  **`note`** sets the description of the next recording.

### Fixed

- A saved state (`savestate`, the web view's state download, `/api/instrument`) failed with a Persistence plot in the layout: the plot's
  drawing helper had the name of the trace list a state reads.

### Changed

- DC offset removal is pysdrlib's (`Device.dc_correction`, a running mean), a control instead of the block average pyspecan took
  off itself, and `--no-dc-block` still starts with it off. It is applied as the radio's samples are read, so recordings, the `--keep`
  buffer and trigger recordings have the DC offset removed too (before, only the display did): turn it off (`radio dc off`) to
  keep the raw samples.
- EMI Scan's final measurement uses pysdrlib's `sweep(offset=)` to put the radio's DC spike off the signal, in place of tuning
  off by hand.

## 0.8.0 (2026-12-06)

### Upgrading

- Install pysdrlib 0.8.0 or later and, for the DSP plots, rpps 0.10.0 or later (`pip install "pyspecan[dsp]"`).
- A pyspecan on a machine that reaches a radio on a pysdrlib server needs the server upgraded too: pysdrlib 0.8.0's
  remote protocol does not talk to an older one. A USRP B2xx on a server is now `b210-0`, not `uhd-0` (`-d
  radiohost/uhd` still works).
- New optional pieces: `pip install "pyspecan[audio]"` for listening through the speakers (a WAV file needs nothing). `--scpi`, `--hislip` and
  `--vxi11` have no login: they listen on 127.0.0.1 unless you give another address.
- A web view now gives its radio up after 5 minutes with no browser open (`--idle_release 0` keeps the old behavior).

### Breaking

- `FreqPlot.rbw()` is `bin_rbw()`: `rbw` is the plot's new RBW setting.
- Frequencies and rates are floats in Hz, parsed and printed by `pysdrlib.units`. `pyspecan.obj` (`Frequency`) is
  removed: `Model.get_fs()` and `get_cf()` return floats.
- `-st` / `--sweep_time` takes a time with a unit (`50`, `0.1s`); a bare number is still milliseconds.
- `--Fs` and `--cf` given on the command line win over the sink's defaults (a given `--Fs 1` was taken for "not
  given"), and a file or radio's own values apply only when you give none.
- FFT sizes are a power of two from 2**2 to 2**20; `-n` refuses others.
- `pyspecan.plots.markers` is a package (one module per kind family) and `pyspecan.plots.dsp.structure` too; import
  from `pyspecan.plots.markers` as before, but the modules inside moved. `Controller.model`, `source` and `plots`,
  `PlotSet.plots`, `tabs` and `globals` and `Sink.samples` are read-only.
- The sinks and Frame Raster follow pysdrlib 0.8.0 (`open()` for `connect()`, `File.read` for `next`) and rpps 0.10.0
  (`survey` for `find_signals`, `identify.signals` for `profile`).

### Added

**Measurements and plots**

- Marker kinds **sem** (spectrum emission mask: segments of offset from the channel edge, dBc or absolute, margin per
  segment, pass / fail in the log) and **spurs** (peaks outside the carrier against a limit), and channel presets
  (LTE, Wi-Fi 20 MHz, FM) for the channel and ACPR markers.
- **Zero Span**: the level at one frequency against time through a Gaussian RBW filter, in any level unit, with a free
  run, video or rf power trigger (a level to drag, pre-trigger percent).
- **Sweep segments**: ranges with a resolution bandwidth and averaging of their own (`150k-30M:9k;30M-1G:120k`); markers and channel
  measurements work on the uneven grid.
- **EMI Scan**: a sweep through the CISPR bands' 6 dB filters (Gaussian approximation) with a limit line and a **final** measurement
  of the strongest peaks (dwell time, peak, quasi-peak, average, margin to the limit).
- **Decode standards**: pick BLE advertising, Wi-Fi (11a/b/n, 2.4 and 5 GHz), ZigBee, GSM, LTE or NR and a channel number, and Decode
  sets the RPPS profile and the frequency.
- **Frequency Stability** plot: a carrier's frequency, drift and Allan deviation against averaging time.
- **Noise correction** on the PSD (store noise, `noise_corr`): the power measurements subtract the analyzer's own noise.
  Channel power and ACPR through a root raised cosine filter (`filter` rrc, WCDMA's preset), presets for NR, Wi-Fi 40 to 160 MHz,
  Bluetooth, ZigBee and GSM, a **noise** density marker and a **counter** marker (peak frequency to a fraction of a bin).
- **Frequency mask trigger** (`trig_mode` mask, `mask`, `mask_side` on the PSD): only the frames that break a frequency mask are
  kept, and the **probability of intercept** (the 100% duration and the chance for a given signal length) on Persistence.
- **External trigger** for Zero Span (`trig_mode` external): a software event (`*TRG`, the web page's Trigger, the console's
  `trigger`) makes the next block the triggered one.
- **Noise Figure** plot: the Y-factor method with a noise source (ENR as a number or a table), captured hot and cold over
  a number of blocks, with a receiver calibration for a device's own noise figure and gain.
- **Pulse** plot: each block's pulses found at the 50% crossings between the base and top levels, with width, rise and
  fall (10 to 90%), period, duty, top and peak level, droop and overshoot in a table, and the repetition rate and jitter.

**Levels, units and calibration**

- **EMC limit lines**: the limit marker's `preset` has CISPR 32 class A and B radiated and conducted limits and FCC part 15 radiated limits,
  with an `offset` for a margin.
- **Transducer** table (`--transducer`, a CSV of `frequency, dB` added to every calibrated unit) and **calibrate** (`calibrate <id> <dBm>`,
  SCPI `CALibration:LEVel`): read the strongest peak as a known power to set Cal.
- **dBuV/m** level unit: dBuV plus an antenna factor table (`--antenna file.csv`, a CSV of `frequency, dB`, interpolated),
  on the spectra, Sweep and Zero Span.
- An `average` display detector (the mean of the envelope), and the **quasi-peak** and **cispr average** trace modes with
  the time constants of CISPR band A, B or C/D (`cispr_band`, `auto` from the center frequency); the readout warns when
  the RBW is not the band's.
- A spectrum plot has its own **RBW** (`rbw=3k`; `auto`, the default, follows the model's FFT size): it transforms
  with the power of two nearest it for its window, and the model reads blocks long enough for the biggest. **VBW**
  takes a bandwidth too (`vbw=3k`; a bare number is still bins), and linked plots with different RBWs each find their
  own `auto` reference level.
- Levels in dBmV and dBuV (across 50 ohm), next to dBm.
- The level calibration of a radio (pysdrlib's level table or calibration, less its chain's gain) scales the calibrated
  units on its own: the new global **Cal source** (`auto`, `manual`, `--cal_source`) says whether it or the manual Cal
  wins. The readout shows where levels come from and their accuracy, and warns over the station's `max_input_dbm`.
- A limit marker can follow a line through `freq:level` points (`1M:-40, 2M:-50`, a step by repeating a frequency); the
  line is drawn, the margin is the least distance to it, and every change of verdict is logged. `export <id> limits
  <file>` (and `?what=limits` on the web API) saves the log as CSV.

**Controlling it and getting results out**

- SCPI over TCP (`--scpi [HOST:]PORT`, 127.0.0.1 by default, no login): IEEE 488.2 basics and the error queue, the
  tuning, FFT size, sweep time, a plot's RBW, VBW, detector, window, unit and reference level, any plot setting, trace
  data, markers and state store / recall (`pyspecan.controller.scpi`).
- Save and recall the whole instrument: `savestate <file>` / `recall <file>` (console), `GET /api/instrument` and the
  `state_load` operation (web), `Controller.save_state()` / `load_state()`: the layout, tuning, FFT size, overlap and sweep
  time, and what the traces and references hold.
- **HiSLIP** (`--hislip`): the SCPI commands as a VISA instrument (`TCPIP::host::hislip0::INSTR`).
- **VXI-11** (`--vxi11`): the same as `TCPIP::host::inst0::INSTR`, for VISA clients without HiSLIP (portmapper on port 111, or the port given).
- **Listening**: `listen am|fm|nfm|usb|lsb [freq] [bw] [file.wav]` demodulates a signal to the speakers (`pyspecan[audio]`) or a WAV file.
- Marker functions: **to center** and **to ref** on point, peak and counter markers tune the analyzer to the marker and put the plot's
  reference level at it.
- Console scripts: `run <file>` (stops at the first failing line) and `wait <seconds>`.
- **Record on trigger** (`trigrec <dir> [before] [after]`, SCPI `TRIGger:RECord`): a SigMF file around each mask, gated or external
  trigger event, with a pre-trigger buffer.
- **Report**: the plots' latest frames as one HTML page (drawings, readouts, tables, limit logs): the web Report button,
  `report <file>`, SCPI `MMEMory:STORe:REPort`, `Controller.report()`.

**Running it**

- Radio options matching pysdrlib's: `--remote SERVER`, `--label`, `--init KEY=VALUE` and `--arg KEY=VALUE`; `-d`
  takes a pysdrlib target (`radiohost`, `radiohost/hackrf-0`, `radiohost:5556/hackrf@SERIAL`, `tcp://host:port`).
- `--idle_release TIME` (default 5 minutes, `0` never): the web view gives its radio up after that long with no browser open (a hosted
  radio is released for others to claim, a local one stops streaming) and takes it back when one connects.
- Running as a service (`docs/guide/server.md`): `--autoplay`, systemd `Type=notify` (READY and STOPPING), a clean stop
  on SIGTERM that releases the radio, `--no-log_time`, and a unit file in the guide.
- A live status line on the terminal while the web and tk views play (pysdrlib's `Status`); `--no-status` turns it off.
- A job that finds the oldest supported pysdrlib and rpps in CI, and the browser tests in the Linux jobs.
- Contributing checklists for adding a plot, marker kind, setting and command.
- **The web view on a phone** (tested at Android Chrome and iPhone sizes): one plot fills the screen with chips to switch between
  plots, Source and Inspector open as bottom sheets, a ⋮ menu holds the less used buttons, and touch targets are larger.

### Changed

- Faster ticks: the spectrogram computes only the row it shows (1.26 to 0.44 ms), PSD 3.4 to 1.9 ms, Power vs Time
  4.3 to 1.9 ms, Persistence 12.4 to 5 ms, Scalogram 14 to 12 ms; the web view handles messages off the event loop,
  encodes no frame when no client can take one and deflates once for full and lean variants; Cyclic Spectrum runs on a
  background job.
- The web page is tighter: a smaller base font and less padding and margin in the toolbar, panels, plot headers, tables
  and menus, so more fits on screen.
- Failures are reported to the view's status and stderr (`Controller.report_error`) instead of printed or swallowed.
- The trace logger is pysdrlib's.

### Fixed

- Persistence with `every` above 1 crashed: its update counters collided with the histogram state.
- A DSP background job published its result, error and time separately, and a reset orphaned a running thread; it
  publishes one tuple and is reused. Signal Profile keeps its capture while its job is busy.
- A failed signal search was tried once per plot per block; it is tried once per block.
- FFT sizes that are not a power of two got a wrong exponent.
- `--list` ignored `--remote`, and `-d radiohost` (a bare host name) was documented as picking a radio on that server,
  but pysdrlib reads a bare name as a driver: write `-d radiohost/` (the help and guides say so).
- The web and tk Source panel named a radio on a server `RemoteDevice`; it says its id (`b210-0`).
- Samples lost while playback was paused (no browser connected, or Stop) were counted as lost by the radio: the count
  starts when playback resumes.
- Decode's declared cost (7 PSDs) was far above its measured median (0.5 to 0.8).
- A duplicate `finish_cl()` and a dead `stop` branch are gone.
- A plot that fails on one block no longer leaves its error in the status until you act: it clears when the next block
  renders cleanly (the traceback still goes to stderr and the log).
- A NaN or zero-power bin no longer turns the whole spectrogram image to noise.
- The last, shorter block of a file is documented and tested; web messages wait for the controller lock on their own
  worker thread instead of the shared pool; `Stream.win` is the plain window again.

## 0.7.1

The release before this changelog: see the [GitHub releases](https://github.com/Anonoei/pyspecan/releases).
