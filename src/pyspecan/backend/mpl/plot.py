from matplotlib.axes import Axes
from matplotlib.figure import Figure

from .ax import Ax, BlitAx

# plt.style.use('dark_background')

class _Plot:
    """Generic plotting parent"""
    __slots__ = ("_fig", "_canv", "_axs")
    def __init__(self, fig: Figure):
        self._fig = fig
        self._canv = fig.canvas
        self._axs = {}

    def update(self):
        """Update plot"""
        self._canv.draw()

    @property
    def fig(self):
        return self._fig

    @property
    def canvas(self):
        return self._canv

    def ax(self, name) -> Ax:
        return self._axs[name]

    def has_ax(self, name) -> bool:
        return name in self._axs

    def axes(self):
        return [v for v in self._axs.values()]

    def add_ax(self, name, ax: Axes):
        """Add new axes"""
        self._axs[name] = Ax(ax)

    def cla(self, name=None):
        if name is None:
            for ax in self._axs.values():
                ax.cla()
        else:
            self.ax(name).cla()

class Plot(_Plot):
    def __init__(self, fig: Figure):
        super().__init__(fig)
        for i, ax in enumerate(fig.axes):
            self._axs[i] = Ax(ax, self)

class BlitPlot(_Plot):
    """Plot supporting blitting"""
    __slots__ = ("_bg", "_content", "_cid")
    OVERLAY = "hov_" # artists named so are drawn last, and again alone by update_overlay
    def __init__(self, fig: Figure):
        super().__init__(fig)
        for i, ax in enumerate(fig.axes):
            self._axs[i] = BlitAx(ax, self)
        self._bg = None
        self._content = None # the canvas with everything but the overlay
        self._cid = self._canv.mpl_connect("draw_event", self._on_draw)

    def update(self):
        cv = self.canvas
        fig = cv.figure
        if self._bg is None:
            self._on_draw(None)
        else:
            cv.restore_region(self._bg) # type: ignore
            self._draw_animated()
            # cv.blit(self._fig.bbox)
            cv.blit(fig.bbox)
        cv.flush_events()

    def update_overlay(self):
        """Draw the overlay again over what the last `update` drew, the rest is not drawn again"""
        if self._content is None:
            self.update()
            return
        cv = self.canvas
        cv.restore_region(self._content) # type: ignore
        self._draw_artists(overlay=True)
        cv.blit(cv.figure.bbox)
        cv.flush_events()

    def add_ax(self, name, ax: Axes):
        self._axs[name] = BlitAx(ax)

    def _on_draw(self, event):
        cv = self.canvas
        if event is not None:
            if event.canvas != cv:
                raise RuntimeError
        self._bg = cv.copy_from_bbox(cv.figure.bbox) # type: ignore
        self._draw_animated()

    def _draw_animated(self):
        self._draw_artists(overlay=False)
        self._content = self.canvas.copy_from_bbox(self._fig.bbox) # type: ignore
        self._draw_artists(overlay=True)

    def _draw_artists(self, overlay: bool):
        for ax in self._axs.values():
            if not ax.ax.get_visible():
                continue
            # in zorder like a normal draw (image under lines), a stable sort keeps the creation order within one
            for name, art in sorted(ax.artists.items(), key=lambda a: a[1].get_zorder()):
                if name.startswith(self.OVERLAY) == overlay:
                    self._fig.draw_artist(art)
