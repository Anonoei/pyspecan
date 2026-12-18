"""WEB Controller

The browser is a thin view: it receives `state` and `frame` messages over a
websocket and sends back `cmd` / `set` / `plot` messages. Everything else
(plots, playback, settings) lives in the shared controller core.
"""
import asyncio
import json
import pathlib
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect

from ...model.model import Model
from ...model.sink.file import SinkFile
from ...plots import PLOTS, colormap, parse
from ...plots.drag import TOOLS
from ...plots.frame import IMAGE, LINE, SCATTER, THREE_D, Frame
from ...utils import args
from ...view.WEB.base import View as GUI
from ...view.WEB.base import WebConfig
from ..base import Controller as _Controller
from .api import API
from .websocket import WebSocketManager
from .wire import Encoder, encode_json


def args_ctrl(parser):
    ctrl = args.get_group(parser, "View (WEB)")
    ctrl.add_argument("-p", "--port", type=int, default=WebConfig.port, help="http port")
    ctrl.add_argument("--host", default=WebConfig.host, help="bind address, use 0.0.0.0 to expose on the network")
    ctrl.add_argument("--root", default=None, help="restrict the browser's file picker to this directory")
    return ctrl

def same_origin(origin: str | None, host: str) -> bool:
    """May a websocket with this Origin header talk to the server it reached as `host`? A browser always says where the page
    that opens one came from, and any page can open one: only pyspecan's own may (a script sends none). The host is compared,
    not the port, which a proxy's `Host` header may leave out"""
    return origin is None or urlsplit(origin).hostname == urlsplit(f"//{host}").hostname

class Controller(_Controller):
    """WEB Controller"""
    FEATURES = {LINE, SCATTER, IMAGE, THREE_D} # 3d: drawn by the page (app-draw.js), turned with the mouse

    def __init__(self, model: Model, view: GUI, **kwargs):
        super().__init__(model, view, **kwargs)
        self.view: GUI = self.view # type hints
        self.root = pathlib.Path(kwargs["root"]).resolve() if kwargs.get("root") else None
        if self.root is not None and not kwargs.get("record_dir"):
            self.record_dir = self.root # recordings land where the browser can open them
        # start up is over: what was named until now was the operator's, what comes from a page stays under --root
        parse.restrict(self.root)

        self._worker = ThreadPoolExecutor(1, thread_name_prefix="ws-message") # messages wait for the lock here, not in the shared pool
        self.ws = WebSocketManager(self)
        self.encoder = Encoder()
        self.api = API(self)
        self.setup_routes()

        self.view.on_quit = self.quit
        self.start_stream()

    # --- routes --- #
    def setup_routes(self):
        app = self.view.app
        app.include_router(self.api.router)

        @app.websocket("/ws")
        async def websocket_endpoint(websocket: WebSocket):
            if not same_origin(websocket.headers.get("origin"), websocket.headers.get("host", "")):
                self.log.warning("refused a websocket from a page of another origin: %s", websocket.headers.get("origin"))
                await websocket.close(code=1008)
                return
            client_id = await self.ws.connect(websocket, joining=True)
            try:
                # the state takes the lock, and asks the radio: never on the event loop, where a radio that does not answer
                # would stop the page and every other client with it
                for _ in range(3): # something changed while it was built: built again, so the change is not lost
                    seen = self.ws.states
                    state = await asyncio.get_running_loop().run_in_executor(self._worker, self.state_message, True)
                    if seen == self.ws.states:
                        break
                await self.ws.join(client_id, state)
                while client_id in self.ws.clients: # a failed send drops the client
                    msg = json.loads(await websocket.receive_text())
                    if msg.get("type") == "ack":
                        self.ws.ack(client_id)
                        continue
                    if msg.get("type") == "visible": # the page went to / came back from the background
                        self.ws.set_visible(client_id, bool(msg.get("value")))
                        continue
                    error = await asyncio.get_running_loop().run_in_executor(self._worker, self.handle_message, msg) # it waits for the lock a block holds
                    if error:
                        await self.ws.send(client_id, {"type": "error", "data": error})
            except WebSocketDisconnect:
                pass
            finally:
                self.ws.disconnect(client_id)

    # --- core hooks --- #
    CONSOLE_STATUS = True
    HERE = "the pyspecan server" # the radios attached where pyspecan runs, as a browser elsewhere sees them

    def can_stream(self) -> bool:
        return self.ws.watching()

    def console_parts(self) -> list[str]:
        n = len(self.ws.clients)
        return [*super().console_parts(), f"{n} client{'s' if n != 1 else ''}"]

    def deliver(self, frames: dict[str, Frame], status: dict):
        """Runs serialized (under the controller lock), so the encoder's previous frame is the one published last"""
        if not self.ws.ready(): # every client is busy or hidden: this frame would be dropped, do not encode it
            return
        full, lean = self.encoder.encode(frames, status, lean=self.ws.lean_useful(), full=self.ws.full_needed())
        self.ws.publish(full, frame=True, lean=lean)

    def state_changed(self, radio: bool = True):
        self.ws.publish(self.state_message(full=False, radio=radio))

    # parts of the state that never change while running: a browser gets them once, when it connects
    STATIC_STATE = ("plot_types", "plot_info", "categories", "colormaps", "plot_fields", "drag_tools")
    _static: dict | None = None # colormaps and plot_fields, built on first use

    def get_state(self, radio: bool = True) -> dict:
        """The whole state (also /api/state): with the colormaps, and the setting fields of every plot type"""
        state = super().get_state(radio)
        if self._static is None:
            self._static = {
                "colormaps": {name: colormap.STOPS[name] for name in colormap.names()},
                "drag_tools": list(TOOLS),
                "plot_fields": {name: [s.to_dict() for s in PLOTS.get(name).SETTINGS if not s.hidden] for name in self.plot_types},
            }
        state.update(self._static)
        return state

    def state_message(self, full: bool, radio: bool = True) -> bytes:
        """The state as a message, deflated once for every client. Not `full`: without STATIC_STATE, and a plot's
        "fields" left for the browser to take from plot_fields (a plot's fields are its type's)"""
        state = self.get_state(radio)
        if not full:
            for key in self.STATIC_STATE:
                state.pop(key, None)
            state["plots"] = {pid: {k: v for k, v in p.items() if k != "fields"} for pid, p in state["plots"].items()}
        return encode_json({"type": "state", "data": state})

    # --- file browser --- #
    def _allowed(self, path: pathlib.Path) -> bool:
        return self.root is None or path == self.root or self.root in path.parents

    def set_path(self, value):
        if not self._allowed(pathlib.Path(str(value)).expanduser().resolve()):
            raise ValueError("path is outside the allowed root")
        super().set_path(value)

    def list_dir(self, path: str | None) -> dict:
        """List a directory for the file picker, defaults to the current file's directory"""
        with self.lock:
            sink = self.sink
            cur = sink.get_path() if isinstance(sink, SinkFile) else None
        if not path:
            path = str(pathlib.Path(cur).parent) if cur else (str(self.root) if self.root else ".")
        d = pathlib.Path(path).expanduser().resolve()
        if not d.is_dir():
            d = d.parent
        if not self._allowed(d):
            raise ValueError("path is outside the allowed root")
        entries = []
        try:
            for e in d.iterdir():
                if e.name.startswith("."):
                    continue
                try:
                    is_dir = e.is_dir()
                    entries.append({"name": e.name, "dir": is_dir, "size": 0 if is_dir else e.stat().st_size})
                except OSError:
                    continue
        except PermissionError:
            raise ValueError("permission denied") from None
        entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        parent = d.parent if d.parent != d and self._allowed(d.parent) else None
        return {"path": str(d), "parent": str(parent) if parent else None, "entries": entries}

    # --- client messages --- #
    def handle_message(self, msg: dict):
        """Apply a client message, returns an error string on failure"""
        try:
            kind = msg.get("type")
            if kind == "cmd":
                self.command(msg["cmd"])
            elif kind == "set":
                self.setting(msg["key"], msg.get("value"))
            elif kind == "plot":
                self.plot_command(msg["op"], msg)
            else:
                return f"unknown message type {kind!r}"
        except Exception as e: # also what the radio library raises (Busy, NotController...)
            self.log.warning("client message %s failed: %s: %s", msg, type(e).__name__, e)
            self.state_changed() # resync the client's inputs
            return f"{type(e).__name__}: {e}"
        self.state_changed(radio=kind != "plot") # editing a plot, a marker, the layout: the radio is as it was
        return None

    QUIET_PLOT_OPS = ("set", "marker_set", "marker_act", "resize") # every slider drag, every marker move: logged at debug

    def _tab_add(self, m: dict):
        i = self.add_tab(m.get("name"))
        if m.get("move"): # and moves plot "move" into it
            self.move_plot(m["move"], None, "tab", i)

    def _marker_set(self, m: dict):
        if "params" in m:
            self.set_marker_params(m["id"], m["marker"], m["params"])
        else:
            self.set_marker(m["id"], m["marker"], m["key"], m.get("value"))

    def plot_ops(self) -> dict:
        """What a client's {"type": "plot", "op": ...} message does: op -> function(message)"""
        return {
            "add": lambda m: self.add_plot(m["name"], m.get("tab"), m.get("target"), m.get("where")),
            "del": lambda m: self.del_plot(m["id"]),
            "type": lambda m: self.set_plot_type(m["id"], m["name"]),
            "move": lambda m: self.move_plot(m["id"], m.get("target"), m["where"], m.get("tab")),
            "resize": lambda m: self.resize_split(m["tab"], m["path"], m["sizes"]),
            "tab_add": self._tab_add,
            "tab_rename": lambda m: self.rename_tab(m["tab"], m["name"]),
            "tab_del": lambda m: self.del_tab(m["tab"]),
            "tab_move": lambda m: self.move_tab(m["tab"], m["to"]),
            "tab_show": lambda m: self.show_tab(m["tab"]),
            "link": lambda m: self.link_plot(m["id"], m["target"]),
            "unlink": lambda m: self.unlink_plot(m["id"]),
            "layout_load": lambda m: self.load_layout(m["text"]),
            "trace_restart": lambda m: self.restart_trace(m["id"], int(m["trace"]) - 1),
            "autocouple": lambda m: setattr(self, "message", self.auto_couple(m.get("id"))),
            "autotune": lambda m: setattr(self, "message", self.auto_tune(m.get("id"))),
            "preset_save": lambda m: self.save_preset(m["name"]),
            "preset_load": lambda m: self.recall_preset(m["name"]),
            "preset_del": lambda m: self.delete_preset(m["name"]),
            "register_save": lambda m: self.save_register(m["n"]),
            "register_load": lambda m: self.recall_register(m["n"]),
            "register_del": lambda m: self.delete_register(m["n"]),
            "preset_default": lambda m: self.preset_default(),
            "state_load": lambda m: self.load_state(m["text"]),
            "set": lambda m: self.set_plot(m["id"], m["key"], m.get("value")),
            "marker_add": lambda m: self.add_marker(m["id"], m["kind"], **(m.get("params") or {})),
            "marker_del": lambda m: self.del_marker(m["id"], m["marker"]),
            "act": lambda m: self.plot_action(m["id"], m["action"]),
            "marker_act": lambda m: self.marker_action(m["id"], m["marker"], m["action"]),
            "marker_set": self._marker_set,
        }

    def plot_command(self, op: str, msg: dict):
        if op in self.QUIET_PLOT_OPS:
            self.log.debug("plot %s %s", op, msg)
        else:
            self.log.info("plot %s %s", op, {k: v for k, v in msg.items() if k not in ("type", "op", "text")})
        handler = self.plot_ops().get(op)
        if handler is None:
            raise ValueError(f"unknown plot op {op!r}")
        with self.lock:
            handler(msg)
