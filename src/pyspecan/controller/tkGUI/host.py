"""What `AxesMixin`, `InteractionMixin` and `MarkerTableMixin` use of the `PlotPane` they make up, for type checkers only:
each derives from `Host` under `typing.TYPE_CHECKING` and from `object` at run time (`controller.host` says why)"""
import tkinter as tk
from tkinter import ttk

import numpy as np

from ...backend.mpl.plot import BlitPlot
from ...plots import Scroller
from ...plots.base import Plot
from ...view.tkGUI.panels import Panel
from .base import Controller


class Host:
    ctrl: Controller
    pane: Panel
    pid: str
    plot: Plot
    keep: dict
    plotter: BlitPlot | None
    canvas_widget: tk.Canvas | None
    scrollers: dict[int, Scroller]
    images: dict[int, np.ndarray]
    fr_canv: ttk.Frame

    def _redraw(self) -> None: ...
    def _move_hover(self) -> None: ...
    def _fit_narrow(self, images) -> None: ...
    def scale_range(self, lv) -> tuple[float, float]: ...
    def _on_press(self, event) -> None: ...
    def _on_motion(self, event) -> None: ...
    def _on_release(self, event) -> None: ...
    def _on_leave(self, _event) -> None: ...
    def _marker_op(self, fn) -> bool: ...
