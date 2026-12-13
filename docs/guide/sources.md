# Sources: files, radios and TCP IQ streams

pyspecan reads one block of samples per tick from a sink (`-s`), and draws it in a view (`-v`):

- View (`-v` / `--view`): `web`, `tk` or `cui` (any case). The web view serves http://127.0.0.1:8000; `cui` draws in
  the terminal and needs no plotting library.
- Sink (`-s` / `--sink`): `file`, `live` or `tcpiq`.

```
python3 -m pyspecan --help                                     # the view and sink options; add -v / -s for theirs
python3 -m pyspecan                                            # tkGUI, file: pick one from the window
python3 -m pyspecan -s live -d hackrf                          # tkGUI, live (hackrf)
python3 -m pyspecan -v web -f <file> -F cf32 -fs 250k          # web, file, then open http://127.0.0.1:8000
python3 -m pyspecan -v cui -f <file> -F cf32 -fs 250k          # console, file: type `help`
```

To leave the web view running on a machine nobody sits at (a systemd service, who may connect, other uses), see
[Running as a server](server.md).

How many samples a tick reads is set by `-st` / `--sweep_time` (a time: milliseconds, or with a unit, `50`, `0.1s`), within `--min_fft` / `--max_fft`
realtime frames and `--block_max` samples; `-n` is the FFT size and `--show` the ms between frames. See
[`pyspecan.model`](../api/model.md).

The command line logs what happens to stderr: where the web view serves and every browser that connects (with its
address), commands and settings, files opened, a TCP IQ stream's address and its senders. `--log_level` sets how much
(`trace`, `debug`, `info`, `warning`, `error`; `info` by default, `warning` with the console view, `debug` adds the web
server's requests), and `--log_file <path>` also writes everything to a file. From Python, the loggers are under
`pyspecan` like any library's.

## Files

`-f` names the file and `-F` the sample format, by pysdrlib's names (`cf32`: two float32, a GNU Radio `.cfile`;
`ci16`: two int16, a gqrx `.cs16`; `cu8`: an RTL-SDR `.cu8`...). Without `-F` a SigMF recording (`x.sigmf-meta`)
brings its own format, sample rate and center frequency, and other files the format their extension names; a name that
says nothing is read as `cf32`, and pyspecan says so. `-fs` / `-cf` given win over a recording's.

!!! note "pysdrlib renamed the formats"
    0.5 made the number the bits of one I or Q value: what was `cf64` is `cf32`. 0.9 took the common names: what was
    `ci16t` is `ci16`, and `cui8` is `cu8`. A file named with an old name as its extension is still read by it.

Files are seekable: the views step back and forward, jump, and play from any point.

## Radios (`-s live`)

Live uses [pysdrlib](https://github.com/anonoei/pysdrlib) for hardware SDR abstractions.

- `-d` picks the radio by pysdrlib's target: a driver (`uhd`, `hackrf@<serial>`), or on a pysdrlib server
  `radiohost/` (it picks), `radiohost/hackrf-0` (one it hosts), `radiohost/hackrf` (open a new one) or
  `radiohost:5556/hackrf@<serial>` (one attached to it); `tcp://host:port/...` works too. With no `-d` it uses the
  first radio attached to this machine.
- `--remote radiohost -d hackrf` is `-d radiohost/hackrf`; `--label` chooses a radio by part of its label, and `--init KEY=VALUE` / `--arg KEY=VALUE`
  give a radio here constructor and `open()` arguments (pysdrlib's own option names, see `pysdrlib.options`).
- `--servers radiohost,other:5556` (or the `PYSPECAN_SERVERS` / pysdrlib's `PYSDRLIB_SERVERS` environment variable)
  names known servers. With no `-d` and no radio attached here, it uses the first server that has one. `--list` and
  the radio picker show their radios too.
- `-d none` starts without a radio, to pick one in the view later (`device <target>` in the console); picking "none"
  there closes the one in use. With no `-d`, pyspecan also starts without one when it finds none.
- `--no-local` doesn't look for radios attached to this machine (USB discovery): `--list`, the pickers and a start
  with no `-d` have only the servers'. Useful where a pysdrlib server on the same machine already lists them.
- A radio on a server is **only watched** unless you give `--claim` (or press **Take control** in the web view), which takes it and
  starts it. Without it pyspecan opens the radio, tunes it as asked and releases it for another program to claim.
- `--list` prints every radio it can use, with the options that pick each one.
- `--gapless` reads everything the radio delivers each tick (up to half a second of it) instead of showing the newest block and
  skipping what queued up, so no frame is skipped while the computer keeps up; a loss is counted, and the Persistence plot's `Gaps`
  readout and the [POI claim](verification.md#a-real-time-claim) use it. A backlog shows as lag.
- `--allow-tx` lets a plot make the radio transmit (the Network plot's stimulus). It is off unless given; cable the transmitter to
  the receiver or a load, set the transmit gain, and stay within what you are licensed for.
- **Radio controls**: the Radio section of the web view (and tkGUI), `radio [key [value]]` in the console, SCPI
  `[SENSe:]RADio:OPTion "key",value` and `--gain` / `--option KEY=VALUE` at the start list what the radio has: pysdrlib's
  controls (`pysdrlib.controls`, from what it says the device can do, so a radio without a control does not show it),
  with pyspecan's channel controls first:

    | Key | What |
    |---|---|
    | `channel` | which receive channel is shown, for a radio with several (a USRP B210 has two): `--channel N`; gain, filter, antenna and levels are that channel's |
    | `browse` | listen for pysdrlib servers announcing themselves on the network (`--browse`, needs `pysdrlib[remote]`): the radio picker lists them as they come and go, besides those given with `--servers` |
    | `device_b` | a second radio started with the first at one instant of a clock they share (`--device-b NAME`, with `--serial-b`, `--group-clock external`, and `--group-hardware` to allow real radios): it follows the first's frequency and rate, the Cross Spectrum and Phase Noise cross method compare them. Needs radios that start at a time, a shared reference and PPS (or two simulated radios on one air); not tried on hardware |
    | `pair` | `off`, or another channel received together with the shown one, at the same instants (`--pair N`): the Dual Gain and Cross Spectrum plots compare them, the others show the first |
    | `gain_b` | the second channel's gain, like `gain` |
    | `gain` | the total: `auto` (the least gain with about the best SNR), `auto-clip` (the highest gain that does not clip), a fraction of the range (0-1) or decibels (`30dB`) |
    | `gain:<STAGE>` | one gain stage, in dB, as the device names it (`LNA`, `VGA`, `IF`...) |
    | `gain_mode` | `manual`: the gain set; `agc`: the receiver sets its own; `track` and `track-clip`: `auto` and `auto-clip` kept up to date as the signal changes |
    | `headroom_db` | for the `track` modes: how far under the highest gain that doesn't clip the gain stays, in dB (empty: pysdrlib's, 6 dB where the signal comes and goes; 0 is the highest) |
    | `bandwidth` | the analog filter, the narrowest the radio has that is at least this wide (empty: the radio's choice for the rate) |
    | `antenna` | the receive antenna port, or `auto` (the default: at each frequency the port whose antenna is best there, as the radio's chains say); a port chosen stays chosen. The views show it in their antenna picker, with "auto" first |
    | `ppm` | the error of the radio's reference clock, which pysdrlib corrects frequencies and rates by |
    | `clock` | the reference clock source |
    | `lo_offset` | keep the radio's LO this far below the center (negative: above), for a radio with pysdrlib's DDC: its leakage and DC spike move off the center, and out of the band beyond half the sample rate (`--lo-offset 1.5M`). The radio runs faster, and retunes where it would have panned |
    | `dc` | remove the radio's DC offset (the spike at the center): pysdrlib's `dc_correction`, on by default, `--no-dc-block` starts with it off. Recordings have it removed too: turn it off to keep the raw samples |
    | `spectrum_inversion` | where the radio's chain mirrors the spectrum (a converter with its LO above the signal): put it the right way round (on), in the plots and in recordings, which say so. Done here, like `dc` |
    | `set:<name>` | each of the radio's own settings (dither, test modes...), as the driver lists them; `set:bias_t` is power on the antenna connector for an LNA or LNB, never recalled from a saved state |

  The radio refuses what it cannot do and the view says so; `--option` stops the start for a radio that refuses it.
  Only who controls a hosted radio can change it, except `dc` and `spectrum_inversion`, which are done here on what arrives. The controls are
  in a saved state (`savestate`), so a recall puts the gain stages, filter and reference error back.
- A gain the radio changes by itself (gain mode `track`) is followed: the views and the levels show the new one.
- A rate the radio can't keep up with (`caps.max_rate` for the channels streaming: an RTL-SDR over 2.56 MS/s, a B210 with two
  channels over half its rate) is warned of in the web, tk and console status lines and the log: samples will be lost. The
  console's `radio` command prints the highest rate to count on, with the radio's own account of itself (clock source, reference
  and LO locks, temperature, when its transmitter was calibrated), which the web shows beside the radio's name.
- Record: every sample the radio delivers goes to a SigMF recording (cf32, with its rate, frequency, the radio, how
  it received: its chain, gains, antenna port, and where samples were lost) while it plays, even when the display skips
  blocks to keep up. Web and tkGUI: "Record"; console: `record [path|stop]` (a path ending in a format's extension,
  `.cs16`, `.cu8`..., records the samples in that format, with `<path>.sigmf-meta` beside them). Recordings without a path go to `--record_dir` (default: here; the web view's `--root` when given),
  named `pyspecan-<UTC time>-<center>Hz.sigmf`. The web view never takes a path from the browser.
- The status line counts samples the radio lost (overflows). A block with samples lost in or before it starts the
  plots' frame streams over, instead of joining samples that do not follow each other.
- A span wider than the sample rate is the Sweep plot's: see [Plots](plots.md#spectrum).

## TCP IQ streams (`-s tcpiq`)

TCPIQ takes `--tcp_host`, `--tcp_port`, `--tcp_listen`, `--tcp_timeout`, and `--tcp_fmt`: what the sender sends
(`cf32` by default, two float32 as GNU Radio sends; `ci16` two int16; `cu8` two uint8, an RTL-SDR's layout...).

The views show where the stream comes from (the address listened on, or the server), who sends and the rate samples
arrive at, flagged when it is more than 10% off `-fs`; the log says when a sender connects, drops or takes over. The stream says
nothing about its rate, so `-fs` stays what it is: "Use measured rate" (console: `fs measured`) takes the measured
one, right only for a sender paced in real time (one replaying a file arrives at network speed).

While the web or tk view plays, a line on the terminal (pysdrlib's `Status`, redrawn in place, only when stderr is a terminal) says
what it is doing: `playing  1 MHz @ 100 MHz  18 fps  lag 0.02 s  2 clients`. `--no-status` turns it off; the console view does
not have it, it draws the terminal itself.
