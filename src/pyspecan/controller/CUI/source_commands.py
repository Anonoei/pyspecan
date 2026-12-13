"""The commands about the stream and the radio: status, device, record, play, seek, tuning, FFT size"""
from typing import TYPE_CHECKING

from pysdrlib import controls, units

from ...model.base import ModelConfig, check_nfft
from ...model.sink.radio_options import GROUP_ORDER
from ...plots.parse import fmt_hz
from ..setup import measurement

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class SourceCommands(Host):
    """Commands of the CUI controller that run the stream (they read its `model`, `sink` and `view`)"""
    def cmd_status(self, args):
        st = self.get_state()
        print(f"  sink {st['sink']}  fs {st['fs']}  cf {st['cf']}  nfft {st['nfft']}  overlap {st['overlap']}")
        print(f"  block {st['block_size']} samples ({st['sweep']} ms, asked for {st['sweep_samples']})  show {st['show']} ms")
        for key, note in st.get("notes", {}).items():
            print(f"  {key}: {note}")
        radio = st.get("radio")
        if radio:
            print(f"  radio {radio['device']} ({radio['control']}{', ' + str(radio['lag']) + ' s behind' if radio['lag'] else ''}{', spectrum mirrored, corrected' if radio.get('inverted') else ''})")
            for a in radio.get("antennas", []):
                print(f"    antenna {'*' if a['selected'] else ' '} {a['label']}")
            if radio["dropped"]:
                print(f"    {radio['dropped']:,} samples lost by the radio")
            if radio["recording"]:
                print(f"    recording {radio['recording']['seconds']:g} s to {radio['recording']['path']}")
            elif radio["record_error"]:
                print(f"    {radio['record_error']}")
        stream = st.get("stream")
        if stream:
            where = f"listening on {stream['address']}" if stream["listen"] else f"server {stream['address']}"
            line = f"  stream from {stream['peer'] or '(waiting for a sender)'} ({where})"
            if stream["measured"]:
                line += f", arriving at {fmt_hz(stream['measured']).replace('Hz', 'S/s')}" + (" (not the declared rate: `fs measured` uses it)" if stream["mismatch"] else "")
            print(line)
        if "path" in st:
            print(f"  file {st['path'] or '-'}  format {st['fmt']}  at {st['cur_samp']}/{st['max_samp']}  {st['time_cur']} / {st['time_tot']}")
        if self.message:
            print(f"  {self.message}")

    def cmd_setup(self, args):
        """setup [plot]: the signal chain from input to display, and what is being measured (by the plot given, else the first)"""
        state = self.get_state()
        pid = args[0] if args else next(iter(self.plots.visible()), None)
        print("  measuring  " + "   ".join(f"{m['name']} {m['value']}" for m in measurement(self, pid)))
        for i, block in enumerate(state["setup"], 1):
            print(f"  {i}. {block['name']:<10} " + ", ".join(block["lines"]))

    def cmd_radios(self, args):
        live = self.sink.live_status() if hasattr(self.sink, "live_status") else None
        self.radios_listed = live.get("radios_seen") if live else None # what the status line said changed is now listed
        for r in self.radios():
            print(f"  {r['label']:<70} device {r['target']}" if r["target"] else f"  {r['label']}")

    def cmd_device(self, args):
        self._need(args, 1, "device <target>")
        self.setting("device", args[0])
        self.cmd_status([])

    def cmd_antenna(self, args):
        """antenna [port]: list the receive antennas of the radio, or select one"""
        sink = self._need_radio_ports()
        if args:
            self.setting("antenna", " ".join(args))
        for a in sink.antennas():
            print(f"  {'*' if a['selected'] else ' '} {a['label']}{'  (spectrum mirrored, corrected)' if a['inverted'] else ''}")

    def cmd_savebuffer(self, args):
        """savebuffer [path]: write the last --keep seconds to a SigMF file"""
        print(f"  saved to {self.save_buffer(' '.join(args) or None)}")

    def cmd_note(self, args):
        """note [text]: what the next recording says it is"""
        if args:
            self.setting("record_note", " ".join(args))
        print(f"  note: {self.record_note or '(none)'}")

    def cmd_radio(self, args):
        """radio [key [value]]: the radio's controls and their values, or set one (see `radio_options`)"""
        sink = self._need_radio()
        if args:
            self._need(args, 2, "radio <key> <value>")
            self.set_radio(args[0], " ".join(args[1:]))
            print(f"  {self.message}")
        status = sink.status()
        if status.get("hardware_text"):
            print(f"  {status['hardware_text']}")
        if status.get("max_rate"):
            print(f"  keeps up to {units.format(status['max_rate'], 'Hz')} with the channels streaming")
        shown = sorted(status["options"], key=lambda o: (o.get("advanced", False), GROUP_ORDER.index(o["group"]) if o.get("group") in GROUP_ORDER else len(GROUP_ORDER)))
        width = max((len(o["key"]) for o in shown), default=0)
        label = max((len(o["label"]) for o in shown), default=0)
        heading = None
        for o in shown:
            now = "Expert" if o.get("advanced") else o.get("group", "")
            if now != heading: # a heading for each group of basic controls, then the expert ones
                heading = now
                print(f"  {heading}")
            value = controls.show(o["value"])
            unit = f" {o['unit']}" if o.get("unit") else ""
            choices = f"  ({', '.join(o['choices'])})" if o.get("choices") else ""
            note = (f"  [{o['inactive']}]" if o.get("inactive") else "") + (f"  ({o['note']})" if o.get("note") else "")
            print(f"    {o['key']:<{width}} {o['label']:<{label}} {value}{unit}{choices}{note}")

    def _need_radio_ports(self):
        sink = self._need_radio()
        if not sink.antennas():
            raise ValueError("this radio has no selectable antennas")
        return sink

    def cmd_record(self, args):
        """record [path|stop]: record the radio's samples while playing, or stop recording"""
        if args and args[0] == "stop":
            self.stop_record()
            print(f"  {self.message}")
            return
        path = self.start_record(" ".join(args) or None)
        self.playing = False # here playing is the `start` loop, which is what reads (and so records)
        print(f"  recording to {path}: `start` plays and records, `record stop` ends it")

    def _radio_cmd(self, cmd):
        self.command(cmd)
        self.cmd_status([])

    def cmd_draw(self, args):
        self.draw()

    def _read(self, cmd):
        self.command(cmd)
        if self.message:
            print(self.message)
        self.draw()

    def cmd_next(self, args):
        self._read("next")

    def cmd_trigger(self, args):
        self._read("trigger")

    def cmd_prev(self, args):
        self._read("prev")

    def cmd_reset(self, args):
        self.command("reset")
        self.frames.clear()
        self.scrollers.clear()
        print("reset")

    def cmd_start(self, args):
        limit = int(args[0]) if args else None
        self.command("start")
        count = 0
        try:
            while self.playing and (limit is None or count < limit):
                if not self.tick():
                    break
                count += 1
                if self.view.tty:
                    self.draw(clear=True)
        except KeyboardInterrupt:
            pass
        finally:
            self.playing = False
        if self.message:
            print(self.message)
        if not self.view.tty:
            self.draw()

    def cmd_seek(self, args):
        self._need(args, 1, "seek <sample>")
        self.setting("samp", args[0])

    def cmd_open(self, args):
        self._need(args, 1, "open <path>")
        self.setting("path", " ".join(args))
        self.cmd_status([])

    def cmd_fmt(self, args):
        self._need(args, 1, "fmt <format>")
        self.setting("fmt", args[0])

    def cmd_fs(self, args):
        self._need(args, 1, "fs <rate|measured>")
        self.setting("fs", args[0])
        if args[0].strip().lower() == "measured":
            print(f"  fs {units.format(self.model.get_fs(), 'Hz')}")

    def cmd_cf(self, args):
        self._need(args, 1, "cf <freq>")
        self.setting("cf", args[0])

    def cmd_nfft(self, args):
        self._need(args, 1, "nfft <n>")
        n = int(args[0])
        if n > ModelConfig.nfft_exp_max: # a size, not an exponent
            n = check_nfft(n).bit_length() - 1
        self.setting("nfft_exp", n)

    def cmd_sweep(self, args):
        self._need(args, 1, "sweep <ms>")
        self.setting("sweep", args[0])

    def cmd_overlap(self, args):
        self._need(args, 1, "overlap <0-1>")
        self.setting("overlap", args[0])

    def cmd_show(self, args):
        self._need(args, 1, "show <ms>")
        self.setting("show", args[0])
