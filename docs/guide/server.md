# Running as a server

The web view (`-v web`) is already a server: it serves the page and a websocket, and does not open a browser. This page
is about leaving it running on a machine with nobody at it: a radio on a Raspberry Pi, a capture box, a lab computer
you look at from elsewhere.

```
python3 -m pyspecan -v web -s live -d hackrf --host 0.0.0.0 -p 8000 --autoplay --layout monitor.json
```

| Option | What it does for a service |
|---|---|
| `--host`, `-p` | Where it listens. `127.0.0.1:8000` by default (this machine only); `0.0.0.0` is every interface |
| `--autoplay` | Start playing at launch instead of waiting for someone to press play |
| `--idle_release TIME` | Give the radio up after this long with nobody watching, 5 minutes by default, `0` never ([below](#while-nobody-is-looking)) |
| `--layout FILE` | The plots a browser finds ([Layouts](layouts.md)) |
| `--root DIR` | The browser's file picker (and recordings) stay inside this directory |
| `--record_dir DIR` | Where a radio's recordings go when no path is given |
| `--no-log_time` | No time in each log line: under systemd the journal adds its own |
| `--log_level`, `--log_file` | How much is logged, and a file with everything |
| `--no-status` | No status line on the terminal (it only shows on a terminal anyway) |

## While nobody is looking

Playback pauses while no browser is connected, and starts again when one is (the web view's `can_stream`): an idle
service reads no samples, does no FFTs and writes nothing. The source stays open the whole time, so a file is where you left
it, and a radio is held (and keeps streaming, losing the samples nobody reads) unless you give it up:

`--idle_release` gives the radio up after that long with nobody watching: **5 minutes** unless you say otherwise (a time:
`30s`, `10m`; a bare number is milliseconds, as for `-st`; `0` never gives it up). A radio on a pysdrlib server is **released**: it stops receiving and shows as free, so another
program can claim it. A radio attached to this machine **stops streaming** and stays open. The next browser to connect takes
it back and carries on; if another program took it meanwhile, the page says so and you only watch (`claim` it). Nothing is
given up while recording, and the SCPI, HiSLIP and VXI-11 servers do not count as watching. Several browsers can look at once: every frame is encoded once for all of them, and a client
that cannot keep up skips frames instead of slowing the others.

## As a systemd service

Install it in its own environment, as a user that can reach the radio ([USB access](https://anonoei.github.io/pysdrlib/guide/installing/#per-radio)
in pysdrlib's guide):

```
python3 -m venv /opt/pyspecan
/opt/pyspecan/bin/pip install "pyspecan[web]" # add [dsp] for the signal analysis plots
```

`/etc/systemd/system/pyspecan.service`:

```ini
[Unit]
Description=pyspecan spectrum analyzer
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
User=pyspecan
ExecStart=/opt/pyspecan/bin/python -m pyspecan -v web -s live -d hackrf \
    --host 127.0.0.1 -p 8000 --autoplay --layout /etc/pyspecan/monitor.json \
    --record_dir /var/lib/pyspecan --no-log_time
StateDirectory=pyspecan
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```
systemctl daemon-reload && systemctl enable --now pyspecan
journalctl -u pyspecan -f
```

- **`Type=notify`:** pyspecan tells systemd it is ready once the server accepts connections (`READY=1`, with the address
  as the status in `systemctl status`), and that it is stopping (`STOPPING=1`). `systemctl start` returns when it is
  really up, and `After=pyspecan.service` in another unit means what it says. Without systemd nothing is sent.
- **Stopping:** `systemctl stop` sends SIGTERM. pyspecan stops playback and lets go of the radio (a radio on a pysdrlib
  server is detached from, not left streaming), then ends with that signal, which systemd counts as a clean stop. Ctrl-C
  does the same from a terminal.
- **Restarts:** settings, layout and options are read at launch. Change them, then `systemctl restart pyspecan`.
- **As yourself, without root:** the same file as `~/.config/systemd/user/pyspecan.service` (leave out `User=` and
  `WantedBy=multi-user.target`, use `WantedBy=default.target`), and point `--record_dir` and `--layout` at paths you own, then
  `systemctl --user enable --now pyspecan`.
  `loginctl enable-linger $USER` keeps it running when you are logged out.

## Who can reach it

**There is no login.** Whoever can open the page can retune the radio, start and stop recordings and browse and open the files under
`--root` (without it, every directory and file the service's user can read). A web page from somewhere else open in the
same browser can't: the websocket refuses another origin (a proxy in front has to pass `Host` through). Choose how it is exposed:

- **Only this machine** (`--host 127.0.0.1`, the default), reached with an SSH tunnel: `ssh -L 8000:127.0.0.1:8000 pi`,
  then http://127.0.0.1:8000. Nothing else to set up.
- **A private network** (a lab LAN, a VPN such as WireGuard or Tailscale): `--host` is the interface's address, or
  `0.0.0.0` for all of them, and `--root` names the one directory the browser may look in.
- **The internet**: not directly. Put a reverse proxy that does the login and the TLS in front, and keep pyspecan on
  `127.0.0.1`. The page uses a websocket at `/ws`, so the proxy has to pass `Upgrade` through; in nginx:

```nginx
location / {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 1h;
    auth_basic "pyspecan";
    auth_basic_user_file /etc/nginx/pyspecan.htpasswd;
}
```

## SCPI

`--scpi 5025` serves SCPI commands on a TCP port, for a script or a lab program (a socket, pyvisa's `TCPIP::host::5025::SOCKET`):

```
$ printf '*IDN?\nSENS:FREQ:CENT 100M\nINIT\nTRAC:DATA? TRACE1\n' | nc 127.0.0.1 5025
```

It sets and reads the tuning, FFT size, sweep time, a plot's RBW, VBW, detector, window, unit and reference level, any
other plot setting, reads a trace's points, adds markers and reads what they measure, stores and recalls the instrument
state, takes `*TRG` as an external trigger event, and writes an HTML report; the commands are listed in `pyspecan.controller.scpi`. Plots are picked by a number after a node (`SENS2:BAND:RES`),
in layout order. **It has no login, like the page:** the default is `127.0.0.1`, and `--scpi 0.0.0.0:5025` lets anyone who
can connect retune the radio and write the state files it is given paths for. Keep it on the machine or a private network
and tunnel to it (`ssh -L 5025:127.0.0.1:5025 pi`).

### HiSLIP

`--hislip` (127.0.0.1:4880, or `--hislip 0.0.0.0` / `--hislip host:port`) serves the same commands over HiSLIP, the
protocol VISA uses for `TCPIP::host::hislip0::INSTR`, so lab software finds the analyzer as an instrument without the raw
socket's `::5025::SOCKET`. It is protocol version 1.0 in synchronized mode: one command answered before the next, the status
byte (bit 2 is the error queue), locks that are granted and keep nobody out, device clear and trigger (`*TRG`); no overlap, no
TLS, no service requests. **It has no login, like the page and `--scpi`:** keep it on the machine or a private network. It
was written from the specification and tested against a client written from it and against pyvisa-py's, not against
the VISA library of the instrument software you use: report what does not connect.

### VXI-11

`--vxi11` serves the commands over VXI-11 (`TCPIP::host::inst0::INSTR`), the older VISA protocol that instruments and
software from before HiSLIP speak. It is ONC-RPC on TCP: a portmapper, which VISA looks for on **port 111** (a port only a
privileged process may bind: run as root, give the interpreter `CAP_NET_BIND_SERVICE`, or lower
`net.ipv4.ip_unprivileged_port_start`), and the core channel on a port it picks. `--vxi11 :1111` or `--vxi11 host:port` puts
the portmapper elsewhere, for a client you can tell where to look. The status byte, device clear, trigger and the locks are as
in HiSLIP; there is no abort or interrupt channel (so no service requests) and no UDP portmapper. Prefer HiSLIP where the
client has it. **It has no login either.** Tested against a client written from the specification, pyvisa-py's and python-vxi11's (a separate implementation, against the real process).

## Other ways to use it

- **In a container.** [Docker](docker.md) runs the web view, on a radio or on files.
- **A radio on one machine, the analyzer on another.** Run [`pysdrlib server`](https://anonoei.github.io/pysdrlib/guide/server/)
  where the radio is, and pyspecan anywhere: `-d radiohost/` (it picks a radio), `-d radiohost/hackrf-0`, or
  `--remote radiohost -d hackrf`, or `-d none --servers radiohost` to open no radio until somebody picks one. Several programs can watch the same radio, and `--claim` takes control of a free one
  ([Sources](sources.md)). Without it a radio pyspecan opens there (`-d radiohost/b210@SERIAL`) is set up and released,
  not started: it stays free for another program until you claim it. That keeps the radio's USB and drivers in one place and the heavy plots on a faster computer.
  A server hosts its radios receive-only unless it was started with `--allow-tx`, so the Network and Loopback plots, which transmit, need that on the server as well as `--allow-tx` here.
- **A fixed band on a wall screen.** `--autoplay --layout monitor.json` with the web view, and a browser in kiosk mode
  (`chromium --kiosk http://pi:8000`). The layout holds the plots, their settings and markers; save one from any view with
  "Save layout".
- **A receiver for another program's I/Q.** `-s tcpiq --tcp_listen --tcp_port 1234` waits for a sender (GNU Radio's TCP sink, or any program that
  writes raw I/Q to a socket in a `--tcp_fmt` format) and plots what arrives; `--tcp_host` connects to a sender instead.
- **Captures on a server.** `-s file` with `--root /data/captures` lets people browse and open recordings from a
  browser without a copy on their own machine.
- **Recording.** The Record control (web and tk) or the console view's `record` writes a SigMF file in `--record_dir`
  while the radio plays: playback, and so recording, pauses with no browser open, so keep one connected for a long
  capture (a kiosk page does). A radio hosted on a pysdrlib server can record to that server's disk with
  `pysdrlib record`, which needs no viewer.
- **A terminal over SSH.** `-v cui` needs no browser, window system or plotting library: the plots are drawn as text in
  the terminal, `help` lists the commands.
- **In your own program.** `SpecAn(..., run=False)` builds the model, view and controller and leaves them for you
  ([Using pyspecan from Python](library.md)); the web view can be served from a script the same way.

## Checking on it

```
systemctl status pyspecan               # active, and the address it serves (the notify status)
journalctl -u pyspecan --since "1 hour ago"
curl -s http://127.0.0.1:8000/api/status        # {"clients": 1, "playing": true}
```

The log lists each browser that connects, with its address, and the radio it opened. A radio that stops delivering samples
is reported in the page and the log (`reconnect` in the radio panel), and with `Restart=on-failure` a crash starts it again
after five seconds.
