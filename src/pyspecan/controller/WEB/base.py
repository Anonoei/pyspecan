"""WEB Controller

The browser is a thin view: it receives `state` and `frame` messages over a
websocket and sends back `cmd` / `set` / `plot` messages. Everything else
(plots, playback, settings) lives in the shared controller core.
"""
import asyncio
import json
import pathlib

from fastapi import WebSocket, WebSocketDisconnect

from ...model.model import Model
from ...plots import PLOTS, colormap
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

class Controller(_Controller):
    """WEB Controller"""
    FEATURES = {LINE, SCATTER, IMAGE, THREE_D} # 3d: drawn by app.js, turned with the mouse

    def __init__(self, model: Model, view: GUI, **kwargs):
        super().__init__(model, view, **kwargs)
        self.view: GUI = self.view # type hints
        self.root = pathlib.Path(kwargs["root"]).resolve() if kwargs.get("root") else None
        if self.root is not None and not kwargs.get("record_dir"):
            self.record_dir = self.root # recordings land where the browser can open them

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
            client_id = await self.ws.connect(websocket)
            try:
                await self.ws.send(client_id, self.state_message(full=True))
                while client_id in self.ws.connections: # a failed send drops the client
                    msg = json.loads(await websocket.receive_text())
                    if msg.get("type") == "ack":
                        self.ws.ack(client_id)
                        continue
                    if msg.get("type") == "visible": # the page went to / came back from the background
                        self.ws.set_visible(client_id, bool(msg.get("value")))
                        continue
                    error = await asyncio.to_thread(self.handle_message, msg) # it waits for the lock a block holds
                    if error:
                        await self.ws.send(client_id, {"type": "error", "data": error})
            except WebSocketDisconnect:
                pass
            finally:
                self.ws.disconnect(client_id)

    # --- core hooks --- #
    def can_stream(self) -> bool:
        return self.ws.watching()

    def deliver(self, frames: dict[str, Frame], status: dict):
        """Runs serialized (under the controller lock), so the encoder's previous frame is the one published last"""
        if not self.ws.ready(): # every client is busy or hidden: this frame would be dropped, do not encode it
            return
        full, lean = self.encoder.encode(frames, status, lean=self.ws.lean_useful())
        self.ws.publish(full, frame=True, lean=lean)

    def state_changed(self, radio: bool = True):
        self.ws.publish(self.state_message(full=False, radio=radio))

    # parts of the state that never change while running: a browser gets them once, when it connects
    STATIC_STATE = ("plot_types", "plot_info", "categories", "colormaps", "plot_fields")
    _static: dict | None = None # colormaps and plot_fields, built on first use

    def get_state(self, radio: bool = True) -> dict:
        """The whole state (also /api/state): with the colormaps, and the setting fields of every plot type"""
        state = super().get_state(radio)
        if self._static is None:
            self._static = {
                "colormaps": {name: colormap.STOPS[name] for name in colormap.names()},
                "plot_fields": {name: [s.to_dict() for s in PLOTS.get(name).SETTINGS] for name in self.plot_types},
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
            cur = self.sink.get_path() if self.sink.SEEKABLE else None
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
    def plot_command(self, op: str, msg: dict):
        if op in self.QUIET_PLOT_OPS:
            self.log.debug("plot %s %s", op, msg)
        else:
            self.log.info("plot %s %s", op, {k: v for k, v in msg.items() if k not in ("type", "op", "text")})
        with self.lock:
            if op == "add":
                self.add_plot(msg["name"], msg.get("tab"))
            elif op == "del":
                self.del_plot(msg["id"])
            elif op == "type":
                self.set_plot_type(msg["id"], msg["name"])
            elif op == "move":
                self.move_plot(msg["id"], msg.get("target"), msg["where"], msg.get("tab"))
            elif op == "resize":
                self.resize_split(msg["tab"], msg["path"], msg["sizes"])
            elif op == "tab_add": # and moves plot "move" into it
                i = self.add_tab(msg.get("name"))
                if msg.get("move"):
                    self.move_plot(msg["move"], None, "tab", i)
            elif op == "tab_rename":
                self.rename_tab(msg["tab"], msg["name"])
            elif op == "tab_del":
                self.del_tab(msg["tab"])
            elif op == "tab_move":
                self.move_tab(msg["tab"], msg["to"])
            elif op == "tab_show":
                self.show_tab(msg["tab"])
            elif op == "link":
                self.link_plot(msg["id"], msg["target"])
            elif op == "unlink":
                self.unlink_plot(msg["id"])
            elif op == "layout_load":
                self.load_layout(msg["text"])
            elif op == "set":
                self.set_plot(msg["id"], msg["key"], msg.get("value"))
            elif op == "marker_add":
                self.add_marker(msg["id"], msg["kind"], **(msg.get("params") or {}))
            elif op == "marker_del":
                self.del_marker(msg["id"], msg["marker"])
            elif op == "act":
                self.plot_action(msg["id"], msg["action"])
            elif op == "marker_act":
                self.marker_action(msg["id"], msg["marker"], msg["action"])
            elif op == "marker_set" and "params" in msg:
                self.set_marker_params(msg["id"], msg["marker"], msg["params"])
            elif op == "marker_set":
                self.set_marker(msg["id"], msg["marker"], msg["key"], msg.get("value"))
            else:
                raise ValueError(f"unknown plot op {op!r}")
