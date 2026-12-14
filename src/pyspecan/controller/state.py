"""What a controller tells its view: the state (everything shown), the status (what changes while streaming) and what
plot types there are"""
import datetime as dt
from typing import TYPE_CHECKING

from pysdrlib import units

from ..model.sink.file import FORMATS, SinkFile
from ..model.sink.live import SinkLive
from ..plots import CATEGORIES, PLOTS
from ..utils.time import strfmt_td
from . import setup

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


class StateMixin(Host):
    """The state of a Controller as the views read it"""
    @property
    def sink(self):
        return self.model.sink

    def get_status(self) -> dict:
        """The parts of the state that change while streaming"""
        status = {"playing": self.playing, "message": self.message}
        if self.keeper is not None:
            status["kept"] = round(self.keeper.held_seconds(), 1)
        radio = self.sink.live_status()
        if radio is not None: # what changes block to block, the rest of the radio is in the state
            status["radio_live"] = radio
        stream = self.sink.stream_status()
        if stream is not None:
            status["stream"] = stream
        sink = self.sink
        if isinstance(sink, SinkFile):
            status.update({
                "cur_samp": sink.cur_samp,
                "time_cur": strfmt_td(dt.timedelta(seconds=sink.cur_time())),
            })
        return status

    def plot_info(self) -> dict:
        """{plot type: its category and what it does} for the plot types this view draws, see plots.base.About"""
        types = self.plot_types
        if self._plot_info is None or self._plot_info[0] != types:
            self._plot_info = (types, {name: PLOTS.get(name).about() for name in types})
        return self._plot_info[1]

    def plot_groups(self) -> list[tuple[str, list[str]]]:
        """[(category, plot types)] in CATEGORIES order, only the ones that have any"""
        info = self.plot_info()
        return [(c, [n for n in self.plot_types if info[n]["category"] == c]) for c in CATEGORIES
                if any(info[n]["category"] == c for n in self.plot_types)]

    def derived(self) -> str:
        """What the sample rate and FFT size give, for a view to show under them: `Bin 9.766 kHz, block 21.0 ms`"""
        fs, nfft = self.sink.get_fs(), self.model.get_nfft()
        if not fs or not nfft:
            return ""
        return f"Bin {units.format(float(f'{fs / nfft:.4g}'), 'Hz')}, block {1000 * self.model.get_block_size() / fs:.1f} ms"

    def get_state(self, radio: bool = True) -> dict:
        """Everything a view shows. `radio` False: the radio's state as it was last asked for (it takes calls to the
        device, and a plot edit does not change it)"""
        with self.lock:
            sink = self.sink
            state = {
                **self.get_status(),
                "sink": type(sink).__name__,
                "record_note": self.record_note,
                "notes": dict(self.tuning_notes),
                "presets": self.presets(),
                "factory_presets": self.factory_presets(),
                "registers": self.registers(),
                "keep": None if self.keeper is None else self.keeper.seconds,
                "ready": bool(sink.ready()), # a file chosen, a radio open, a stream connected: else a view says how to get one
                "fs": units.format(sink.get_fs(), "Hz"),
                "cf": units.format(sink.get_cf(), "Hz"),
                "nfft": self.model.get_nfft(),
                "nfft_exp": self.model.get_nfft().bit_length() - 1,
                "overlap": self.model.get_overlap(),
                "block_size": self.model.get_block_size(),
                "derived": self.derived(),
                "sweep": round(self.model.get_sweep_time(), 3),
                "sweep_auto": self.model.sweep_auto,
                "sweep_samples": self.model.get_sweep_samples(),
                "show": self.time_show,
                "plot_types": self.plot_types,
                "plot_info": self.plot_info(),
                "categories": list(CATEGORIES),
                **self.plots.describe(),
            }
            if isinstance(sink, SinkLive):
                if radio or self._radio is None:
                    self._radio = sink.status()
                state["radio"] = self._radio
            if isinstance(sink, SinkFile):
                state.update({
                    "path": str(sink.get_path() or ""),
                    "fmt": sink.get_fmt().name,
                    "formats": FORMATS,
                    "max_samp": sink.max_samp,
                    "time_tot": strfmt_td(dt.timedelta(seconds=sink.tot_time())),
                })
            state["setup"] = setup.chain(self, state.get("radio"))
            return state

