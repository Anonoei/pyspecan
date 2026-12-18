# Changelog

pyspecan is 0.x: a minor version may rename or remove things, and old names are not kept as aliases. Every release lists
what breaks under **Breaking**, with what to use instead. Each release is tagged `vX.Y.Z` on GitHub, and the same version
is on PyPI.

## 0.9.1 (2026-12-18)

### Highlights

- Zooming a frequency plot in the web view raises its resolution, and a dragged band asks what to do with it.
- Linked plots zoom together, with an overview strip and Backspace to go back a zoom.
- Python 3.10 to 3.15.

### Upgrading

- Install pysdrlib 0.11.1 or later and, for the DSP plots, rpps 0.12 or later.

### Added

- Python 3.10, 3.11 and 3.15 are supported.
- Zooming a PSD, Spectrogram or Persistence plot in the web view raises its resolution: once the window has too few bins it is
  transformed again with a longer FFT of the newest samples (`Zoom RBW` in the readout), and a spectrogram's history is redrawn
  from the samples its rows were made of (a file's, or what is still kept of a radio's). Markers, measurements and holds read
  the whole span as before.
- Dragging over a frequency plot in the web view selects a band and asks what to do with it: zoom, measure, analyze, select, or
  tune to it. Power Meter, Zero Span and Cepstrum without a band of their own use the selected one.
- Linked plots zoom together (also the `view` setting, `low:high`), and a zoom stays through a retune that still reaches it.
  An overview strip shows the window in the span, Backspace goes back a zoom, and alt-drag zooms a box.

### Changed

- A drag over empty space in the web view no longer draws a channel marker right away: pick Measure > Channel power from the
  menu, or set the plot's **Drag draws** back to `channel`.

## 0.9.0 (2026-12-13)

### Highlights

- Needs pysdrlib 0.11.0. `auto` gain now aims for SNR, and a radio on a server is only watched without `--claim`.
- Two radios on one clock (`--device-b`) for Cross Spectrum, Phase Noise cross, and the new Bearing and Cross Delay.
- Network (analyzer and TDR) and Loopback on the radio's own transmitter, and Sweep Spectrogram across a band wider than the sample rate.
- Time-frequency views, camera presets for the 3D plots, and Cepstrum.
- Real-time triggers (periodic, edge, density), settling time and multicarrier ACLR.
- Spectrogram color levels with a level scale and a time axis, flatness correction, and a better auto ref level.
- Gapless panning, LO offset, antenna `auto`, starting without a radio, and `--browse` for servers on the network.
- Docker images and compose files in `docker/`.

### Upgrading

- Install pysdrlib 0.11.0 or later (on a pysdrlib server too) and, for the DSP plots, rpps 0.11.0 or later. `--browse` needs `pysdrlib[remote]`.

### Breaking

#### Radios
- pyspecan needs pysdrlib 0.11.0 or newer, on a pysdrlib server too.
- A radio on a pysdrlib server is only watched, not taken, unless you give `--claim` (or press Take control in the web view).
- A frequency the radio can't tune is refused, not moved to the nearest, at `--cf`, on a retune and in a Sweep or EMI Scan.
- `--gain auto` (**Auto gain**, the overload badge) is the least gain with about the best SNR. For the highest that
  doesn't clip, what `auto` was, use `auto-clip`.
- The radio's own gain control is `gain_mode=agc` (was `auto`).
- Bias-T is `set:bias_t` (`--option set:bias_t=on`), not `bias_t`.
- The antenna port now follows the frequency (`auto`); choose a port to keep it.

#### Display
- Spectra are averaged in power everywhere: noise reads about 2.5 dB higher than before on the plots that averaged in dB, and agrees with PSD.

#### Files and library
- Format names are pysdrlib's: `ci16`, `ci8`, `cu8` (not `ci16t`, `ci8t`, `cui8`; those file extensions are still read).
- `pyspecan.model.sink.options` is gone: `pysdrlib.options.add_device_args` and `pysdrlib.options.request`.
- `radio_options.Option` and `show` are `pysdrlib.controls.Control` and `show`, the radio pickers in `radios` are pysdrlib's,
  and tuning constants moved to `pyspecan.settings`.

### Added

#### Radios
- The radio list keeps itself current: a radio plugged in or taken out, here or on a server, shows in the picker.
- `--browse` lists the pysdrlib servers that announce themselves on the network, as they come and go.
- `-d none`, or finding no radio, starts without one, to be picked in the view. `--no-local` leaves out the radios of this machine.
- `--device-b` starts a second radio with the first on a shared clock, for the two-channel plots. Tried on simulated radios only.
- The radio's clock source, locks, temperature and calibration show beside its name, and in the console's `radio`.
- A lost reference or synthesizer lock is in every view's status line until regained; a sample rate the radio can't keep up with is warned of.
- A radio whose channels tune on their own sweeps on a second channel (**Sweep on**), so the other plots are not retuned.
- `--lo-offset 1.5M` moves the LO's leakage and the DC spike off the center. Antenna `auto`, the new default, picks the best port at each frequency.
- Gain modes `track` and `track-clip` keep the automatic gain up to date, with the levels kept on one scale; `headroom_db` sets the margin.
- A `spectrum_inversion` control.
- A live radio's center frequency pans without a retune or a gap where the captured band reaches it.
- `--gapless` reads everything the radio delivered instead of the newest block; losses are counted and used by Persistence's POI claim.

#### Spectra and spectrograms
- Flatness correction: a PSD's **store flat** measures the radio's response from a quiet input (`--flat_corr`).
- Spectrograms: **Color min** / **Color max**, **fit levels** and a level scale to drag (web, tk). The y axis is time, and **History** takes a time (`10s`).
- Cepstrum, Spectral Kurtosis and Spur Finder plots.
- PSD triggers: periodic, edge and density, and **Min duration** for the mask, edge and density triggers.
- Persistence: the density of a box, the shortest signal caught with 100 % probability (`poi_tol`), and a `Gaps` line.
- Sweep and EMI Scan say when a step clipped.

#### Time-frequency and 3D
- Spectrogram Slices, Delta Spectrogram, Decay Spectrogram, Occupancy Map, Peak Track, Modulation Map and Floor Trend.
- The 3D Spectrogram gets a peak ridge, a peak track and a level plane; the 3D plots take a `camera` setting (web, tk).

#### Measurements
- Sweep Spectrogram: a waterfall of sweeps across a band wider than the sample rate.
- Bearing and Cross Delay: the direction and delay of a signal between two receivers.
- Network: S21, S11 with a short-open-load calibration, distance to fault and a Smith chart, on the radio's transmitter (`--allow-tx`). Untried on hardware.
- Loopback: response, linearity, and image and LO leakage of the radio's own transmitter and receiver (`--allow-tx`). Untried on hardware.
- Frequency Counter, Power Meter, Lock-in, IQ Quality and Channel Occupancy.
- Phase Noise: `phase` and `cross` methods, and a `trend` of the integrated noise. Frequency vs Time reads settling time (`settle_tol`, `settle_phase`).
- The `acpr` marker takes `carriers` and `spacing` (multicarrier ACLR).
- Scope: `measure`, automatic measurements of the newest sweep. Logic: a keyed carrier as a digital signal, with bits, UART or Manchester decode.

#### Verification and library
- `pyspecan.verify` and `python -m pyspecan selftest`: self-checks and checks against a known stimulus, with a pass / fail report. Not a certificate.
- `selftest --radio NAME` adds what the radio says of itself. `--pulse-response` compares quasi-peak weighting with CISPR 16-1-1 (in tolerance in band A, 1 to 4 dB low at slow rates in B and C/D).
- `pyspecan.measure.network` and `pyspecan.measure.phasenoise`.

#### Running it
- An icon in the web view's tab, on the tk window and the executable, and on the documentation site.
- `docker/`: a Dockerfile and compose files. Releases push images to `ghcr.io/anonoei/pyspecan` and `anonoei/pyspecan` (amd64, arm64).

### Changed

#### Radios
- A radio on a server without `--allow-tx` can't transmit for Network and Loopback, and they say so.

#### Display
- Less CPU: pysdrlib's FFT, and faster VBW smoothing, 3D spectrogram, tk drawing and web persistence.
- Persistence draws at most 1024 columns unless **Width** asks for more: large FFT sizes are several times faster and send less.
- The web side panel follows the signal (Source, Tuning, Radio, Recording, Acquisition), with rare controls under **Expert** and shared ones under **All plots**.
- A measurement bar shows what is being measured, and **Setup** (`o`) the signal chain, editable in place (tk and console too). Settings the mode does not use are greyed out with the reason.
- A value the radio or FFT size cannot give says what it got (`asked 37 Hz, got 39.06 Hz`).
- **Presets** and ten registers save the whole setup (`--preset NAME`, `*SAV` / `*RCL`), with factory layouts.
- **Auto / Manual** beside settings that take `auto`, and **Auto couple**. Sweep time and VBW take `auto`, the new VBW default.
- **Auto tune** (`t`) tunes to the strongest signal. A **Measure** section adds channel power, OBW, ACPR, masks, spurs and limit lines.
- Limit lines are edited as a table or made from a trace, and a failing limit says so (`CALCulate:LIMit:FAIL?`).
- A spectrum plot's traces are a table in the inspector (`traces` in the console).
- An overloaded input is marked on every plot, and a plot with limits says `Limits PASS` or `FAIL`.
- A radio controlled elsewhere has a **Take control** banner; there is a **Band** list, and boxes take units (`0.1s`).
- A 10 by 10 grid over the data, a plot can be dragged from **+ Add plot**, and phones and narrow touch screens get a one-plot layout.

#### Recording
- A path with a format's extension (`cap.cu8`) gets SigMF metadata beside it.
- Record on trigger marks the trigger in the recording.
- A mirrored spectrum is put right as the radio is read, so recordings are too.

#### Documentation
- A Reference section lists every command-line option and environment variable.

### Fixed

#### Display
- Auto ref level could put the noise floor off screen or leave a peak above the top.
- VBW smoothing bent the ends of a trace down.
- Changing a setting or marker while stopped added copies of the last spectrogram row.
- tk: axis ticks kept their old values after a limit changed.

#### Radios and web view
- A Sweep or EMI Scan froze the view and the other plots until it was done: it is now taken in turns (**Steps a turn**, **Alternate**) and shows its progress.
- The **ms** unit key under Sweep time and Show time entered minutes, and **µs** was refused.
- The ✕ of a marker's table row did nothing on a live plot.
- The unit keys under a box stayed up after the panel redrew it.
- The web page froze when the radio stopped answering.
- A 3D surface plot off screen as its data came stayed blank, and so did a spectrogram of a very large FFT.
- `--list` said 0 Hz for a hosted radio.
- The console's `trigrec` command always failed.
- Without tkinter or the `tk` extra, `--help` failed with a traceback.

#### Security
- Any web page open in your browser could drive a pyspecan it could reach, over its websocket. Only pyspecan's own page may now; a reverse proxy must pass `Host` through.
- The correction table settings (`antenna`, `transducer`, `enr`) read files outside `--root`, and quoted them in the error.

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
