"""Markers and measurements on a frequency plot

A plot owns a `MarkerSet`: the markers the user added, each of a registered kind (point, peak,
delta, channel, acpr, obw) with its own parameters. Every render the plot hands the set its latest
unsmoothed trace and gets back what to draw (markers, shaded bands) and the table rows. Because
a marker only needs a trace, any frequency plot can carry them: the PSD, the spectrograms, ...

To add a kind, subclass `MarkerKind`, list its `PARAMS` (the same `Setting`s plots use, so views
build their editors from them) and register it with `@marker_kind("name")`.
"""
from .core import COLUMNS, MARKER_KINDS, SETTING_BW, SETTING_FREQ, SETTING_NOISE, Context, MarkerKind, Result, marker_kind
from .set import MarkerSet

# registering the kinds is importing them, and the order is the one views list them in: basic, band, distortion, emission
# isort: off
from . import basic, band, distortion, emission  # noqa: F401
# isort: on

__all__ = ["COLUMNS", "MARKER_KINDS", "SETTING_BW", "SETTING_FREQ", "SETTING_NOISE", "Context", "MarkerKind", "MarkerSet", "Result", "marker_kind"]
