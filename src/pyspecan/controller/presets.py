"""Named setups ("Save / Recall" and "Preset"): the instrument's state (`save_state`) under a
name in a folder, and the state the controller started with to go back to"""
import json
import pathlib
import re
from typing import TYPE_CHECKING

from .. import settings
from .._env import get as env_get

if TYPE_CHECKING:
    from .host import Host
else:
    Host = object


# the layouts that come with pyspecan: they change the plots and leave the tuning, and what a plot holds, alone
FACTORY = {
    "Spectrum": {"tabs": [{"name": "Main", "layout": {"type": "PSD", "markers": [{"kind": "peak"}]}}]},
    "Spectrum and waterfall": {"tabs": [{"name": "Main", "layout": {"split": "v", "sizes": [0.55, 0.45], "children": [
        {"type": "PSD", "link": "a", "markers": [{"kind": "peak"}]}, {"type": "Spectrogram", "link": "a"}]}}]},
    "Spectrum and persistence": {"tabs": [{"name": "Main", "layout": {"split": "h", "children": [
        {"type": "PSD", "link": "a"}, {"type": "Persistence", "link": "a"}]}}]},
    "Channel measurements": {"tabs": [{"name": "Main", "layout": {"type": "PSD", "markers": [
        {"kind": "channel"}, {"kind": "obw"}, {"kind": "peak"}]}}]},
}

NAME = re.compile(r"^[\w][\w .+-]{0,63}$")


def folder() -> pathlib.Path:
    """Where the presets are kept: $PYSPECAN_PRESETS, else the user's config folder"""
    env = env_get("PYSPECAN_PRESETS")
    if env:
        return pathlib.Path(env).expanduser()
    base = env_get("XDG_CONFIG_HOME")
    return (pathlib.Path(base).expanduser() if base else pathlib.Path.home() / ".config") / "pyspecan" / "presets"


class PresetMixin(Host):
    """Save, recall and delete named setups, and `preset_default`: back to how the controller started"""
    _factory: str | None = None # save_state() at the end of start up

    def note_factory(self):
        """Remember the state now as what `preset_default` returns to"""
        try:
            self._factory = self.save_state()
        except Exception as e: # a source that cannot say its state yet: no default to go back to
            self.log.debug("no default state: %s", e)

    def _preset_path(self, name: str) -> pathlib.Path:
        name = name.strip()
        if not NAME.match(name):
            raise ValueError(f"a preset name is letters, digits, space and . + - _ (up to 64): {name!r}")
        return folder() / f"{name}.json"

    def factory_presets(self) -> list[str]:
        return list(FACTORY)

    def presets(self) -> list[str]:
        d = folder()
        return sorted(p.stem for p in d.glob("*.json")) if d.is_dir() else []

    def save_preset(self, name: str) -> str:
        if name.strip() in FACTORY:
            raise ValueError(f"{name.strip()!r} is a factory preset: pick another name")
        path = self._preset_path(name)
        text = self.save_state()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
        self.state_changed()
        return path.stem

    def recall_preset(self, name: str):
        if name.strip() in FACTORY:
            self.load_layout(json.dumps(FACTORY[name.strip()]))
            return
        path = self._preset_path(name)
        if not path.is_file():
            raise ValueError(f"no preset {path.stem!r} (have: {', '.join(self.presets()) or 'none'})")
        self.load_state(path.read_text())

    def delete_preset(self, name: str):
        path = self._preset_path(name)
        if not path.is_file():
            raise ValueError(f"no preset {path.stem!r}")
        path.unlink()
        self.state_changed()

    def preset_default(self):
        """Back to the tuning, plots and settings the controller started with"""
        if self._factory is None:
            raise ValueError("no default state was kept")
        self.load_state(self._factory)

    # --- numbered registers: *SAV n / *RCL n, kept beside the named presets --- #
    def _register_path(self, n) -> pathlib.Path:
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise ValueError(f"a register is a number 1 to {settings.presets.REGISTERS}, not {n!r}") from None
        if not 1 <= n <= settings.presets.REGISTERS:
            raise ValueError(f"a register is a number 1 to {settings.presets.REGISTERS}, not {n}")
        return folder() / "registers" / f"{n}.json"

    def registers(self) -> list[int]:
        """The registers that hold a setup"""
        d = folder() / "registers"
        return sorted(int(p.stem) for p in d.glob("*.json") if p.stem.isdigit()) if d.is_dir() else []

    def save_register(self, n) -> int:
        path = self._register_path(n)
        text = self.save_state()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
        self.state_changed()
        return int(n)

    def recall_register(self, n):
        path = self._register_path(n)
        if not path.is_file():
            raise ValueError(f"register {int(n)} is empty (it holds: {', '.join(map(str, self.registers())) or 'nothing'})")
        self.load_state(path.read_text())

    def delete_register(self, n):
        path = self._register_path(n)
        if not path.is_file():
            raise ValueError(f"register {int(n)} is empty")
        path.unlink()
        self.state_changed()
