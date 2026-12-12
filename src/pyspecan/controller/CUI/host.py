"""What `PlotCommands` and `SourceCommands` use of the console's Controller, for type checkers only: each derives from
`Host` under `typing.TYPE_CHECKING` and from `object` at run time (`controller.host` says why)"""
from ...plots import Scroller
from ...plots.frame import Frame
from ...view.CUI.base import View as CUI
from ..base import Controller


class Host(Controller):
    view: CUI
    frames: dict[str, tuple[Frame, list]]
    scrollers: dict[tuple, Scroller]

    def draw(self, clear: bool = False) -> None: ...
    def execute(self, line: str) -> bool: ...
    def _need(self, args, n, usage) -> None: ...
