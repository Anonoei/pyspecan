"""Axis ticks on the blitted tk plots: they are part of the background the traces are drawn over"""
from types import SimpleNamespace

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FixedLocator

from pyspecan.backend.mpl.plot import BlitPlot
from pyspecan.controller.tkGUI.axes import AxesMixin


def test_new_ticks_are_in_the_background_a_new_limit_draws():
    fig = Figure()
    FigureCanvasAgg(fig)
    ax = fig.add_subplot()
    plot = BlitPlot(fig)
    plot.add_ax(0, ax)
    drawn = []
    fig.canvas.mpl_connect("draw_event", lambda e: drawn.append(list(ax.yaxis.get_majorticklocs())))
    panel = SimpleNamespace(lim={}, ticks={})
    ticks = lambda lo, hi: ax.yaxis.set_major_locator(FixedLocator(np.linspace(lo, hi, 5))) # noqa: E731
    AxesMixin._set_lim(panel, 0, "y", -105, -5, plot.ax(0).set_ylim, ticks) # type: ignore[arg-type]
    assert not drawn # once a frame, not for each limit that changed
    plot.update()
    assert len(drawn) == 1
    assert drawn[-1] == [-105, -80, -55, -30, -5]
