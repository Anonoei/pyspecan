"""How a signal is cut in time: Hopping (the dwells of a frequency hopper), Bursts (TDMA bursts demodulated one by one)
and Frame Raster (the period the symbols repeat with, and its unique word). Each runs rpps' analysis in the background
(`common.Job`) and draws the latest result"""
# importing registers the plots, and the order is the one the picker lists them in
# isort: off
from . import hopping, bursts, frames  # noqa: F401
# isort: on
