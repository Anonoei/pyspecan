"""What the Controller's mixins (`StateMixin`, `CommandMixin`, `PlaybackMixin`) use of the class they are mixed into,
for type checkers only: each mixin derives from `Host` under `typing.TYPE_CHECKING` and from `object` at run time. A
type checker holds `Controller` to these declarations, so they stay what `controller.base` defines"""
import pathlib
import threading

from ..logger import TraceLogger
from ..model.base import Model
from ..model.sink import Sink
from ..plots import PlotSet, Source
from ..plots.frame import Frame
from .audio import Listener
from .console import ConsoleLine
from .keeper import Keeper
from .trigrec import TriggerRecorder


class Host:
    FEATURES: set[str]
    CONSOLE_STATUS: bool
    log: TraceLogger
    lock: threading.RLock
    latest: dict[str, Frame]
    keeper: Keeper | None
    listener: Listener | None
    trigrec: TriggerRecorder | None
    console: ConsoleLine | None
    _plot_info: tuple | None
    _radio: dict | None
    record_note: str
    record_dir: pathlib.Path
    playing: bool
    running: bool
    message: str
    time_show: float
    idle_after: float | None
    idled: bool
    no_status: bool

    @property
    def model(self) -> Model: ...
    @property
    def source(self) -> Source: ...
    @property
    def plots(self) -> PlotSet: ...
    @property
    def sink(self) -> Sink: ...
    @property
    def plot_types(self) -> list[str]: ...

    def render(self) -> dict: ...
    def redraw(self) -> None: ...
    def reset_plots(self) -> None: ...
    def deliver(self, frames: dict[str, Frame], status: dict) -> None: ...
    def state_changed(self) -> None: ...
    def step(self, forward: bool = True) -> bool: ...
    def get_status(self) -> dict: ...
    def report_error(self, what: str, error: Exception) -> None: ...
