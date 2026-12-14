# Changelog

pyspecan is 0.x: a minor version may rename or remove things, and old names are not kept as aliases. Every release lists
what breaks under **Breaking**, with what to use instead. Each release is tagged `vX.Y.Z` on GitHub, and the same version
is on PyPI.

## 0.9.0 (Unreleased)

### Highlights

- Needs pysdrlib 0.11.0. `auto` gain now aims for SNR, and a radio on a server is only watched without `--claim`.
- Two radios on one clock (`--device-b`) for Cross Spectrum, Phase Noise cross, and the new Bearing and Cross Delay.
- Network (analyzer and TDR) and Loopback on the radio's own transmitter, and Sweep Spectrogram across a band wider than the sample rate.
- Time-frequency views (Spectrogram Slices, Delta, Decay, Occupancy Map, Peak Track, Modulation Map, Floor Trend), camera presets for the 3D plots, and Cepstrum.
- Real-time triggers (periodic, edge, density), settling time and multicarrier ACLR.
- Spectrogram color levels with a level scale and a time axis, flatness correction, and a better auto ref level.
- Gapless panning, LO offset, antenna `auto`, starting without a radio, and `--browse` for servers on the network.
- The radio list keeps itself current: plug a radio in or out and every view shows it.
- Docker images and compose files in `docker/`.

### Upgrading

- Install pysdrlib 0.11.0 or later (on a pysdrlib server too) and, for the DSP plots, rpps 0.10.1 or later. `--browse` needs `pysdrlib[remote]`.

### Breaking

#### Radios
- pyspecan needs pysdrlib 0.11.0 or newer, on a pysdrlib server too.
- A radio on a pysdrlib server is only watched, not taken, unless you give `--claim` (or press Take control in the web view).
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

#### Radios
- A Sweep or Sweep Spectrogram runs on another receive channel of the radio when that channel tunes on its own (`caps.shared["freq"]` is "channel"; most radios' channels share one tuner and do not), so the channel the other plots read is not retuned and nothing waits for it. **Sweep on** (auto, or the streaming channel) says which; the readout says `Swept on: channel 1`. That channel streams from the first sweep on, at the shown channel's gain and antenna choice, with its own level calibration; it has its own connector, which needs an antenna.
- `-d none` starts without a radio, to be picked in the view; so does finding no radio when `-d` isn't given. `--no-local` lists and opens only the radios of pysdrlib servers.
- The radio list keeps itself current (pysdrlib's `RadioBrowser`): a radio plugged in or taken out, here or on a server, shows in the picker without asking, playing or not.
- `--browse` (needs `pysdrlib[remote]`): listen for pysdrlib servers announcing themselves, so the radio list has the servers on the network as they come and go. No polling of the network.
- `--device-b`: a second radio started with the first at one instant of a shared clock (pysdrlib's `RxGroup`), so the Cross Spectrum and Phase Noise cross method work with two radios as with two channels of one. Losing the common start restarts both. Tried on two simulated radios on one air only.
- The radio's own account of itself (clock source, reference and LO locks, temperature, transmitter calibration, from `Device.status`) beside its name in the web view, and in the console's `radio`.
- The radio's events are heard as they happen (pysdrlib's `on_event`): a lost reference or synthesizer lock is in the status line of every view and the log until it is regained. The sink keeps the newest events and a count of overloaded blocks (`radio_live`: `unlocked`, `overloads`, `events`).
- A sample rate over what the radio can keep up with (`caps.max_rate` for the channels streaming) is warned of in every view and the log.
- `--lo-offset 1.5M` (the `lo_offset` control) moves the LO's leakage and DC spike off the center.
- Antenna `auto`, the new default: the best port at each frequency. `antenna` is an `--option` too.
- Gain modes `track` and `track-clip` keep `auto` or `auto-clip` up to date, and `headroom_db` is how far under the highest gain that doesn't clip they stay (`--option headroom_db=3`).
- A `spectrum_inversion` control.
- A live radio's center frequency pans without a retune or a gap where the captured band reaches it.
- `--gapless` (live): a tick reads everything the radio delivered instead of the newest block, so no frame is skipped while the computer keeps up. Losses are counted, and Persistence's `Gaps` and the POI claim use them.

#### Spectra and spectrograms
- Flatness correction: a PSD's **store flat** measures the radio's response from a quiet input (`--flat_corr`), applied
  to the spectrum plots through the radio, channel and filter (or file) it was measured on.
- Spectrograms: **Color min** / **Color max** and **fit levels**, with a level scale to drag in the web and tk views.
- Spectrograms: the y axis is time, and **History** takes a time (`10s`) as well as rows.
- The spectrum plots use pysdrlib's FFT (`pysdrlib.fft`, which needs pysdrlib 0.10) and compute each frame's power as it is transformed; the same levels, less time.
- Cepstrum: the log spectrum's periodicity (harmonic spacing, echo delay) and the modulation spectrum of the envelope; it marks the peaks it lists.
- Spectral Kurtosis: the kurtosis of every bin's power over time, 0 for noise, -1 for a tone and large for bursts, with the impulsive bins shaded.
- Spur Finder: the lines that persist block after block, as a table and a persistence plot.
- PSD triggers: periodic (a frame every period), edge (the level at a frequency crossing a level) and density (the share of frames passing through a box of frequency and level). **Min duration** qualifies the mask, edge and density triggers (the condition has to last).
- Persistence: reads the density of a box (`dens_freq`), `100% POI, 1 dB` (`poi_tol`: the shortest signal whose best frame reads within that many dB, from the window and overlap) and a `Gaps` line (the samples lost or skipped, and whether the radio could have seen a loss).
- Sweep and EMI Scan say when a step clipped.

#### Time-frequency and 3D
- Spectrogram Slices (cuts at a time and a frequency, lines to drag in the web view), Delta Spectrogram, Decay Spectrogram, Occupancy Map and Peak Track.
- Modulation Map: frequency against the rate each frequency's level varies at, with how far it stands over the bin's own variation as color.
- Floor Trend: each block's noise floor, median and peak against time, and the floor's drift in dB per minute.
- The 3D Spectrogram gets a peak ridge, a peak track on the floor and a level plane.
- 3D plots (3D Spectrogram, Surface Spectrogram, IQ 3D, 3D Constellation) take a `camera` setting: default, waterfall, front, side, top (a spectrogram seen from above) and isometric, in the web and tk views; a drag turns away from it and a double click back.

#### Measurements
- Sweep Spectrogram: a waterfall of sweeps across a band wider than the radio's sample rate (`start`, `stop` or `segments`, as Sweep).
- Bearing: the direction of a signal from the carrier's phase between two antennas (`--pair`, `--device-b`), as a pattern over angle and a waterfall, with a calibrate action for the receivers' own phase and a warning over half a wavelength of spacing.
- Cross Delay: the delay between two receivers (a pair or `--device-b`) by cross correlation, to a fraction of a sample, as a path difference and, with the antenna spacing, an angle of arrival. The benchmark gives its pair plots a second channel, so Cross Spectrum, Dual Gain and Cross Delay can be timed.
- Network: a network analyzer and TDR on the radio's transmitter and receiver. S21 gain and delay (also polar), S11 calibrated with a short, open and load, shown against distance and on a Smith chart, with a window choice, a gate (the response of the reflections between two distances) and markers on the distance trace and the Smith chart (the readout's `Reflection 1` ... are numbered like the markers). `Continuous` off and a Capture action take one stimulus for each standard and re-analyse the capture with every setting. **Clean transmit** calibrates the transmitter first, where the radio can. It transmits only with `--allow-tx` and its Transmit setting on, which layouts and presets do not save; untried on hardware.
- Loopback: the radio's own transmitter and receiver as a self test, with a Run action and `--allow-tx`: response (gain against frequency), linearity (gain and SINAD against level, the 1 dB compression point) and image and LO leakage from a tone. Clean transmit as in Network. Not tried on hardware.
- Frequency Counter (the strongest tone with its Cramer-Rao uncertainty and the reference's ppm), Power Meter (average, peak, crest, scatter and sensor accuracy in a calibrated unit) and Lock-in (R and phase at a reference, with its noise bandwidth).
- IQ Quality: a receiver's DC offset, gain and phase imbalance and image rejection from noise (blind), or the image and LO leakage of a tone.
- Channel Occupancy: the duty cycle, mean and peak level of each channel of a plan, as a table and a plot, with the quietest and busiest channel.
- Phase Noise: `phase` reads the carrier's phase against time (no window skirt: closer offsets, lower floors, with the receiver's own floor bounded in the readout), `cross` does it on both channels of a pair so the receivers' noise averages away, and `trend` shows the integrated noise of each block against time.
- Frequency vs Time reads the settling time of a frequency (`settle_tol`) and a phase (`settle_phase`) after a step or hop.
- The `acpr` marker takes `carriers` and `spacing`: multicarrier ACLR against the power of all the carriers.
- Scope: `measure`, a scope's automatic measurements of the newest sweep (levels, frequency, duty, rise, fall, overshoot).
- Logic: a keyed carrier's envelope as a digital signal with its bit time, and a bits, UART or Manchester decode.

#### Verification and library
- `pyspecan.verify` and `python -m pyspecan selftest`: self-checks of the math, checks on readings made with a known stimulus
  (level, linearity, frequency, filter bandwidth, flatness, noise floor, detector pulse response), a pass / fail / inconclusive
  rule that includes the stimulus's uncertainty, and a json / text / html report with a digest. A self-verification record, not a certificate.
- `selftest --pulse-response` compares the quasi-peak weighting with CISPR 16-1-1's pulse response: inside the tolerance in band A, 1 to 4 dB low at slow rates in B and C/D (documented, not changed). `--reference table.json` compares with the table of the standard you hold.
- `checks.poi_claim` (`measure.poi`) decides a real-time analyzer's probability of intercept claim: the analysis, the speed, and gaps it could see.
- `python -m pyspecan selftest|evaluate --radio NAME [--serial S] [--max-age-days N]` adds what the radio says of itself (reference and LO locked, the age of its level calibration, its temperature since) to the report. `verify.traceability.radio(dev)` gives them as report facts and checks (read with getattr, so a file, a stream or a radio without a field gives less).
- `pyspecan.measure.network` (a network analyzer's and TDR's calculations: stimulus, delay, transfer function and coherence, one-port calibration, reflections against distance; they need a transmitter to use on a device) and `pyspecan.measure.phasenoise`.

#### Running it
- An icon: in the web view's browser tab, on the tk window and the executable, and on the documentation site.
- `docker/`: a Dockerfile and compose files for the release and for a checkout (the Docker guide).
- The release workflow pushes the image to `ghcr.io/anonoei/pyspecan` and Docker Hub (`anonoei/pyspecan`: `X.Y.Z` and `latest`, amd64 and arm64) after PyPI has the release; the `Dockerfile`'s `PYSPECAN_VERSION` build argument picks the release.

### Changed

#### Radios
- A radio on a server that wasn't started with `--allow-tx` can't transmit for the Network and Loopback plots: they say so, and the server guide too.

#### Display
- Spectra are averaged in power everywhere (RT Spectrogram rows, the rt framing of the 3D and surface spectrograms, Persistence's marker trace and the plots that average a block's frames): noise reads about 2.5 dB higher there than before, and agrees with the PSD plot.
- tk: the crosshair follows the pointer without the plot being drawn again, a scope's older sweeps draw faster, and a very narrow image keeps its tick labels (its y title and level scale make way).
- On an upright phone **+ Add plot** is a **+**, in the toolbar's first row.
- A phone on its side and a narrow touch screen (up to 900 px) get the web page's one-plot layout; on its side a phone also gives the measurement bar's and readouts' height to the plot.
- The web page's plot Inspector and side panels use one layout: the name on the left with a ? that opens what the setting does, every value in one column that ends at the same edge, a value's Auto key inside that column, the trace table on one line a trace, and a marker's actions on their own row.
- The grid is 10 by 10 divisions, drawn over the data (web and tk views).
- The web page's side panel follows the signal: Source, Tuning (center, rate, antenna, band), Radio (state chips, how the gain is set: Manual, Track, Track (safe), then Auto once, the gain), Recording and Acquisition. Rarely changed controls are folded under **Expert** in each (also in the tk view and the console's `radio`), and each section stays open or folded as you left it. The calibration, cursor and analysis settings that apply to every plot are under **All plots**, folded to begin with.
- The web page has a bar under the tabs with what is being measured (center, span, RBW, VBW, sweep, FFT size, reference level, trigger, gain, antenna), each a link to its control, and **Setup** (`o`): the signal chain from input to display, each block going to its settings. Settings the current mode does not use (a trigger's mask under free run) are greyed out with the reason, not hidden. A plot type can be dragged from **+ Add plot** onto the layout. The tk GUI has the same measurement line and a **Setup** button, the console a `setup` command.
- **Presets**: save the whole setup (tuning, radio, plots, traces) under a name and recall it, and a Preset that goes back to how pyspecan started: a menu on the web and in tk, `preset` in the console, `SYSTem:PRESet` and `MMEMory:STORe:PRESet` over SCPI. Factory layouts come with pyspecan, and ten numbered registers hold a state each (`register` in the console, `*SAV n` / `*RCL n` over SCPI).
- **Auto / Manual** beside RBW, reference level and the other settings that take a value or `auto` (web and tk); the measurement bar marks a value set by hand with `man`.
- **Auto couple** (button in Acquisition, `autocouple` in the console, `[SENSe]:COUPle ALL` over SCPI): the sweep time and the plot's RBW, VBW and reference level back to auto in one go. The sweep time and the VBW take `auto` now (the sweep time holds eight frames of the FFT size; the VBW is the smoothing the plot always had), with `[SENSe]:BANDwidth[:RESolution]:AUTO`, `:BANDwidth:VIDeo:AUTO`, `:SWEep:TIME:AUTO` and `DISPlay...:RLEVel:AUTO` over SCPI. A VBW of `auto` is the new default.
- A spectrum plot's traces are a table in the inspector (a row per trace: color, mode, the one markers read, and a button that starts it over), `traces` in the console.
- **Limits**: a limit line is edited as a table of points on the web page, a **from trace** action makes a line along the trace (moved by Offset, the margin), and a limit that starts to fail says so: a message and `FAIL` in the tab's title on the web page (and a beep, when asked for in Measure), a message and the bell in tk, `CALCulate:LIMit:FAIL?` over SCPI.
- **Setup** is editable in place: each block of the chain has its main settings in it (center, rate, FFT size and block time under Capture, each plot's trigger mode, RBW, VBW and window, the gain mode, how long is shown), on the web page and in tk; its name goes to its panel.
- **Auto tune** (web button and `t`, `autotune` in the console): tune to the strongest signal the plot shows and let its reference level follow. tk has an **Auto tune** button too. Auto tune and a marker's **to center** are refused on a file, whose center frequency only labels its samples.
- `--preset NAME` recalls a saved setup at launch.
- **Measure** section in the web side panel: one-touch channel power, occupied bandwidth, ACPR, emission mask, harmonics, TOI, noise, spurs, peak table and limit line, added to the selected plot.
- An overloaded input is marked on every plot (`Input OVERLOAD` in its readout), and a plot with limit markers says `Limits PASS` or `FAIL` in its readout and in the measurement bar.
- A plot's trigger settings are a **Trigger** panel in the web page's side panel, and show only the fields the chosen mode uses. A plot's RBW readout says what was asked for when the FFT size (a power of two) could not give it (`2.44 kHz (asked 3 kHz)`).
- A radio controlled elsewhere is said once, in a banner with **Take control**; the radio's state (gain, lost samples, lock, lag) is a row of chips, and the DDC's settings are under their own heading.
- The web page's **Band** list jumps to a band, a frequency used lately or one you saved; Sweep time and Show time take a unit (`0.1s`); the bin width and block time are shown under the FFT size; a value the radio refuses is marked on its field.
- Labels keep their acronyms in capitals in every view (`DDC`, not `Ddc`).
- The web page calls the radios where pyspecan runs "the pyspecan server", not "this machine".

#### Measurements
- Phase Noise (phase and cross methods) decimates to the band it measures before unwrapping: about six PSDs a block, from about sixteen.

#### Recording
- A path with a format's extension (`cap.cu8`) gets SigMF metadata beside it, which keeps how the radio received.
- Record on trigger marks the trigger in the recording.
- A mirrored spectrum is put right as the radio is read, so recordings are too.

#### Documentation and tools
- The documentation has a Reference section: every command-line option, and the environment variables pyspecan reads.
- Plot costs in the pickers re-measured (the benchmark's medians of three runs), the descriptions of the 3D, Phase Noise, Occupancy and Network plots brought up to date, and the plots guide reorganised (a section each for Cepstrum, Phase noise and Network). The gallery has the instruments scene.
- The suite runs in parallel: `python -m pytest -q -n auto` (pytest-xdist, a file to a worker), about 2.5 times faster; CI and `tools/builder.py -t` do. The benchmark leaves a radio's plot out of its declared-cost check.
- `tools/benchmark.py --runs N` repeats the pass and reports the median cost (default 3).
- The web page's script is six files (`app-core.js`, `-source`, `-layout`, `-panels`, `-draw`, `-main`) instead of one of 2,400 lines; the SCPI command table is three methods.
- Which settings the current mode does not use is decided in one place (`utils.when`; `Plot.inactive()` and each radio control's `inactive`), and the web page, tk and the console `radio` listing all grey out what the server says, with the reason: the gain stages in a tracking mode, the headroom outside one, a trigger's mask or level.
- What a setting was asked for against what it got (an RBW the FFT size cannot give, a rate or frequency the radio snaps, a radio control it rounds) is one note the server keeps (`utils.notes`: `Plot.notes()`, a radio control's `note`, the state's `notes`) and every view shows under the setting: `asked 37 Hz, got 39.06 Hz`. The tk gain entries follow the gain mode like the web page's.

### Fixed

- A pysdrlib server on the same machine as pyspecan was listed twice, once by the address it was given (127.0.0.1) and once by the address it announces itself on (`--browse`), with every radio under both. One server of this machine, whichever address names it, and a radio two addresses reach (same driver and serial) is listed once.
- A Sweep next to a Sweep Spectrogram (no other plot) swept whole, twice a block, and drew no progress. With more than one plot in the layout, sweeps are taken in turns, and several sweeps share the radio a turn a block.
- A Sweep or Sweep Spectrogram froze every other plot for the whole sweep (about 2 s on a radio). With other plots in the layout it is now taken in turns (**Steps a turn**, about 0.3 s of steps by default), one turn on every other block (**Alternate**), so the other plots keep updating; alone it sweeps whole as before. While it is taken the plot says how far it has got (**Progress**, `23/79 steps (29%)`), a Sweep draws the steps measured so far over its last trace, and a Sweep Spectrogram shows the row so far on top of its history, the cells not swept yet at the floor.
- With the gain tracked (`gain_mode=track`), the levels moved with every step the gain took, as much as the step: they are now put on the scale of the gain tracking began at, also inside a block.

- The ✕ of a marker's row in the table under a plot did nothing on a live plot (the table was rebuilt every frame, between the press and the release of the click), and a removed marker stayed in it until the plot's next frame. The values are written into the cells, and the marker leaves at once.

#### Display
- tk: axis ticks no longer keep their old values after a limit (the reference level, say) changes.
- Auto ref level could put the noise floor off screen or leave a peak above the top.
- VBW smoothing bent the ends of a trace down.
- Changing a setting or marker while stopped added copies of the last spectrogram row.

#### Radios and web view
- A wide Sweep or Sweep Spectrogram (a few GHz) made the page crawl: while it was swept each turn sent every bin it had measured (up to a megabyte a frame) and the whole spectrogram history. A Sweep now draws what it has in about two thousand points, and a Sweep Spectrogram sends the row it is making alone, which replaces itself and then the real one.
- The unit keys (Hz, k, M, G) under a box stayed up when the panel redrew the box (as the radio changes), and went away with a click elsewhere. They follow the box that has the focus.
- The web page froze when the radio stopped answering.
- A strong out-of-band signal overloading the converter went unreported behind a DDC (still so over a server).
- A 3D surface plot that wasn't on screen as its data came stayed blank.
- A spectrogram of a very large FFT drew blank on the web page.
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
