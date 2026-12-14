"""Controller for LIVE sink"""
import threading
from tkinter import ttk

from ...model.sink.radio_options import GROUP_ORDER
from .sink import Sink


class SinkLive(Sink):
    def __init__(self, ctrl):
        super().__init__(ctrl)

        v = self.ctrl.view.sink
        self.choices: dict[str, str | None] = {} # label -> what set_device takes
        self.antennas: dict[str, str] = {} # label -> antenna port
        self.option_keys: list = [] # what the option rows were built for
        self.radios_seen = None # the sink's count of changes to the radios and servers there are: the list is made again when it moves
        self.option_shown: dict = {} # key -> what the row says, so only a change is sent
        self.fetched: list | None = None # what the background listing found, taken by the next draw (the window's thread)
        self.fetching = False
        self.list_radios()
        v.cl_cb_dev.bind("<<ComboboxSelected>>", self.handle_event)
        v.cl_cb_dev.bind("<Return>", self.handle_event) # a typed address, tcp://host:5555/id
        v.cl_cb_ant.bind("<<ComboboxSelected>>", self.handle_event)
        v.cl_btn_claim.config(command=self.toggle_control)
        v.cl_btn_reconnect.config(command=lambda: self.ctrl.run_command("reconnect"))
        v.cl_btn_record.config(command=self.toggle_record)

        self.ctrl.view.sink.cl_ent_rx.bind("<Return>", self.handle_event)
        self.ctrl.view.sink.cl_ent_rx.bind("<FocusOut>", self.handle_event)
        self.build_stages()

    def fetch_radios(self) -> list:
        try:
            return self.ctrl.radios()
        except Exception as e: # a server that is down must not stop the window opening
            self.log.warning("listing radios: %s", e)
            return []

    def show_radios(self, radios: list):
        self.choices = {r["label"]: r["target"] for r in radios if r["target"]}
        self.ctrl.view.sink.cl_cb_dev.config(values=list(self.choices))

    def list_radios(self):
        """The radios in the picker, listed now (the window is opening)"""
        self.show_radios(self.fetch_radios())

    def list_radios_later(self):
        """The same, found in a thread (asking servers takes a while: the window keeps drawing) and shown by the next `draw_cl`"""
        if self.fetching:
            return
        self.fetching = True
        def work():
            self.fetched = self.fetch_radios()
            self.fetching = False
        threading.Thread(target=work, name="radio-list", daemon=True).start()

    def draw_cl(self):
        v = self.ctrl.view
        radio = self.ctrl.sink.status() or {}
        seen = radio.get("radios_seen")
        if seen != self.radios_seen:
            first, self.radios_seen = self.radios_seen is None, seen
            if not first:
                self.list_radios_later() # a radio or a server came, went or changed
        if self.fetched is not None:
            radios, self.fetched = self.fetched, None
            self.show_radios(radios)
        control = radio.get("control", "local")
        label = {"none": "Choose a radio", "local": "Radio on this machine", "controlling": "Controlling", "watching": "Watching (controlled elsewhere)"}[control]
        extra = f" - {radio['lag']*1000:.0f} ms behind" if radio.get("lag", 0) > 0.1 else ""
        v.sink.cl_lbl_status.config(text=f"{label}: {radio.get('device', '')}{extra}")
        if radio.get("inverted"):
            v.sink.cl_lbl_status.config(text=v.sink.cl_lbl_status.cget("text") + " (spectrum mirrored, corrected)")
        v.sink.cl_var_dev.set(radio.get("device", ""))
        ants = radio.get("antennas", [])
        self.antennas = {a["label"]: a["port"] for a in ants}
        v.sink.set_antennas(list(self.antennas), next((a["label"] for a in ants if a["selected"]), None))
        v.sink.cl_cb_ant.config(state="disabled" if control == "watching" else "readonly")
        v.sink.cl_btn_claim.config(text="Release" if control == "controlling" else "Claim",
                                   state="normal" if control in ("controlling", "watching") else "disabled")
        tunable = "disabled" if control == "watching" else "normal" # it can only be looked at, not told what to do
        for w in (v.cl_ent_fs, v.cl_ent_cf):
            w.config(state=tunable)
        unused = {o["key"] for o in radio.get("options", []) if o.get("inactive")} # a gain mode that sets the gain itself leaves them to it
        gains = {"gain": v.sink.cl_ent_rx, **{f"gain:{name}": ent for name, ent in v.sink.cl_stage_ents.items()}}
        for key, w in gains.items():
            w.config(state="disabled" if control == "watching" or key in unused else "normal")
        self.draw_gains()
        self.draw_options(radio.get("options", []), control == "watching")

    def draw_options(self, options, watching):
        """The radio's other controls (not gain: the entries above): rows built when the radio's set changes, else their values follow it"""
        options = [o for o in options if o["key"] != "gain" and not o["key"].startswith("gain:")]
        options.sort(key=lambda o: GROUP_ORDER.index(o["group"]) if o.get("group") in GROUP_ORDER else len(GROUP_ORDER)) # stable: pysdrlib's order within a group
        v = self.ctrl.view.sink
        keys = [(o["key"], o["kind"], tuple(o.get("choices") or ()), o.get("group"), o.get("advanced")) for o in options]
        if keys != self.option_keys:
            self.option_keys = keys
            _, widgets = v.set_options(options)
            for key, widget in widgets.items():
                if isinstance(widget, ttk.Checkbutton):
                    widget.config(command=lambda k=key: self.set_option(k))
                else:
                    widget.bind("<<ComboboxSelected>>", lambda _e, k=key: self.set_option(k))
                    widget.bind("<Return>", lambda _e, k=key: self.set_option(k))
                    widget.bind("<FocusOut>", lambda _e, k=key: self.set_option(k))
        try:
            focused = self.ctrl.view.root.focus_get()
        except KeyError: # a combobox's list holds the focus (tkinter cannot name its window)
            focused = None
        for o in options:
            value = o["value"]
            shown = bool(value) if o["kind"] == "bool" else ("" if value is None else str(value))
            self.option_shown[o["key"]] = shown
            if v.cl_option_widgets[o["key"]] is not focused: # not what is being typed in
                v.cl_option_vars[o["key"]].set(shown)
            off = (watching and o["key"] != "dc") or bool(o.get("inactive")) # a viewer, or a mode that does not use it
            v.cl_option_widgets[o["key"]].state(["disabled"] if off else ["!disabled"])

    def set_option(self, key):
        v = self.ctrl.view.sink
        value = v.cl_option_vars[key].get()
        if value == self.option_shown.get(key):
            return # nothing changed (a focus leaving the entry)
        try:
            self.ctrl.set_radio(key, value)
        except Exception as e:
            self.log.warning("%s: %s", key, e)
            v.cl_lbl_status.config(text=f"{key} not set: {e}")
            return
        self.draw_cl()

    def draw_tb(self, status):
        """Samples lost and the recording, every block"""
        live = status.get("radio_live")
        if live is None:
            return
        parts = []
        if live.get("unlocked"):
            parts.append(f"NOT LOCKED: {live['unlocked']}")
        if live.get("rate_warning"):
            parts.append(live["rate_warning"])
        if live["dropped"]:
            parts.append(f"{live['dropped']:,} samples lost by the radio")
        if live.get("overload"):
            parts.append(f"OVERLOAD: {live['overload']}")
        rec = live["recording"]
        if rec:
            parts.append(f"Recording {rec['seconds']:.1f} s to {rec['path']}")
        elif live["record_error"]:
            parts.append(live["record_error"])
        v = self.ctrl.view.sink
        v.cl_lbl_live.config(text="\n".join(parts))
        v.cl_btn_record.config(text="Stop recording" if rec else "Record")

    def toggle_record(self):
        live = self.ctrl.sink.live_status() or {}
        self.ctrl.run_command("record_stop" if live.get("recording") else "record")

    def toggle_control(self):
        control = (self.ctrl.sink.status() or {}).get("control")
        self.ctrl.run_command("release" if control == "controlling" else "claim")
        self.build_stages()

    def build_stages(self):
        """(Re)build one gain entry per stage the device declares"""
        v = self.ctrl.view.sink
        for ent in v.set_stages(self.ctrl.model.sink.rx_stages()).values():
            ent.bind("<Return>", self.handle_event)
            ent.bind("<FocusOut>", self.handle_event)
        self.draw_gains()

    def draw_gains(self):
        m = self.ctrl.model.sink
        v = self.ctrl.view.sink
        if set(m.rx_stages()) != set(v.cl_stage_vars): # another radio, or none
            return self.build_stages() # (which draws them)
        g = m.get_rx()
        v.cl_var_rx.set("" if g is None else f"{g:.2f}")
        for name, var in v.cl_stage_vars.items():
            var.set(str(m.get_rx_stage(name)))

    # --- GUI bind events and setters --- #
    def handle_event(self, event):
        if event.widget == self.ctrl.view.sink.cl_cb_dev:
            self.set_device(self.ctrl.view.sink.cl_var_dev.get())
        elif event.widget == self.ctrl.view.sink.cl_cb_ant:
            self.set_antenna(self.ctrl.view.sink.cl_var_ant.get())
        elif event.widget == self.ctrl.view.sink.cl_ent_rx:
            self.set_rx(self.ctrl.view.sink.cl_var_rx.get())
        else:
            for name, ent in self.ctrl.view.sink.cl_stage_ents.items():
                if event.widget == ent:
                    self.set_rx_stage(name, self.ctrl.view.sink.cl_stage_vars[name].get())
                    break

    def set_device(self, device):
        target = self.choices.get(device, device) # a listed label, or a typed target
        self.ctrl.apply_setting("device", target)
        self.list_radios()
        self.build_stages()

    def set_antenna(self, label):
        self.ctrl.apply_setting("antenna", self.antennas.get(label, label)) # shows what the radio refuses
        self.draw_cl()

    def _failed(self, e):
        """Say why a gain was not applied (it is easy to type dB in the 0-1 entry), the next draw replaces it"""
        self.log.warning("gain: %s", e)
        self.ctrl.view.sink.cl_lbl_status.config(text=f"Gain not set: {e}")

    def set_rx(self, gain):
        try:
            self.ctrl.set_radio("gain", gain)
        except Exception as e:
            self.draw_cl()
            return self._failed(e)
        self.draw_cl()

    def set_rx_stage(self, name, gain):
        try:
            self.ctrl.set_radio(f"gain:{name}", gain)
        except Exception as e:
            self.draw_cl()
            return self._failed(e)
        self.draw_cl()
