# Layouts

A layout is a set of view tabs, each one an arrangement of plots with their settings, links and markers. Only the
shown tab's plots run, so a tab of heavy DSP plots costs nothing until you open it (its plots keep what they had, and
pick up from the block shown when you come back).

Within a tab, plots share the area as a split tree: a split lays its children side by side or stacked, each with its
share of the space, and a child can be a split itself. So a PSD can be as tall as a spectrogram and a persistence
stacked beside it:

```
+-----------+--------------+
|           | Spectrogram  |
|    PSD    +--------------+
|           | Persistence  |
+-----------+--------------+
```

## In a running view

- **Move a plot**: drag it by its header onto a side of another plot, and it docks there, sharing that plot's place.
  Drop it on a tab to move it to that tab, or on the strip under the plots to put it under everything.
- **Resize**: drag the gap between two plots (web) or the sash (tkGUI). Double-click a gap to share it equally.
- **Tabs**: "+" adds a tab, a click shows one. Web: double-click a tab to rename it, drag it to reorder, ✕ removes it
  with its plots. tkGUI: right-click a tab to rename, move or remove it.
- **Settings**: click a plot to select it, and the inspector on the right shows its settings, markers, link, actions
  and export. Its ⋯ menu has the same actions, moves it to another tab or removes it. Both side panels fold away
  ("☰" and "Inspector" in the web view, "Source" and "Inspector" in tkGUI) to give the plots the room.
- Web: the left panel follows the signal: **Source**, **Tuning**, **Radio**, **Recording**, **Acquisition** and the selected plot's
  **Trigger** (only what its mode uses), then **All plots** (calibration, cursor, analysis). Less used controls are folded under
  **Expert**, and each section stays as you left it. The bar under the tabs shows what is being measured (center, span, RBW,
  VBW, sweep, FFT size, reference level, trigger, gain, antenna): click one to go to its control. **Setup** (`o`; its blocks can be edited in place, and a click on a block's name goes to its panel) shows the
  signal chain from input to display, and a click on a block goes to its settings.
- Web: ⤢ in a plot's header fills the tab with it until you click it again.
- Phone (a screen under 760 px wide, a phone on its side, or a touch screen up to 900 px wide): one plot fills the screen, the chips under the tabs switch between the tab's plots,
  "Source" and "Inspector" open as sheets (tap outside to close), and ⋮ holds Reset, Report, Trigger and the layout files.
  Plots not shown keep their last frame. On its side, a phone also drops the measurement bar,
  the plot's readouts and the file time, to leave the height to the plot.
- Console: `layout` prints the tabs and the shown one's tree, `tab <n>` shows a tab, `tab new|rename|del`, and
  `move <id> left|right|above|below <target>`, `move <id> end`, `move <id> tab <n>`. Settings the mode does not use are greyed out, with the reason as a tooltip. Drag a plot type from **+ Add plot** onto the layout to dock it where you drop it. The tk GUI has the same line and a **Setup** button; the console has `setup`.

## From the command line

`--plot` adds a plot to the current row, `--row` starts a new row, and `--tab NAME` starts a new tab. A plot is its
name (case and spaces don't matter) then `key=value` settings; `link=<name>` links plots that share a name,
`marker=<kind>[:key=value,...]` adds a marker.

```
python3 -m pyspecan -v web -f <file> -F cf32 -fs 250k --cal_db -10 \
    --plot "PSD vbw=5 unit=dBm link=a marker=peak" --plot "spectrogram link=a" \
    --row --plot "persistence show_max=on" --tab Time --plot "scope trig_mode=roll time_div=10u"
```

Rows are the quick way in: each row is plots side by side, and the rows are stacked. Any other arrangement (a plot
spanning rows, sizes) is made by dragging, then saved.

## Layout files

Every view can save its current layout (web and tkGUI: "Save layout", console: `save <file>`) as JSON, and load one
back ("Load layout", `load <file>`). Launch with it using `--layout <file>`:

```json
--8<-- "examples/layout.json"
```

A split is `{"split": "h" | "v", "sizes": [...], "children": [...]}`: "h" side by side, "v" stacked, `sizes` their
shares (left out: equal). A plot is `{"type": ..., "settings": {...}, "link": ..., "markers": [...]}`. `"active"` is the
index of the tab shown first. Settings left out keep their defaults. Linked plots take the first one's shared (level,
processing) values, also across tabs, and `globals` (calibration, the DSP analysis settings) apply to every plot; a
global flag given on the command line (`--cal_db`) wins over the layout's. Files saved by pyspecan 0.7 (`"rows"` of
plots) still load, as one tab.

## Saving the whole instrument

A layout is what to draw. A **state** is an analyzer's save / recall: the layout, the tuning (`fs`, `cf`), FFT size,
overlap and sweep time, and what every plot's traces and stored reference hold, so a max hold or a frozen trace comes
back as it was. In the console, `savestate <file>` and `recall <file>`; on the web, `GET /api/instrument` downloads it and
the `state_load` plot operation recalls it; from Python, `Controller.save_state()` and `load_state(text)`. A state
that is not valid changes nothing. A setting the source will not take (a radio controlled elsewhere) is reported after the
rest is in. Traces are kept for the FFT size they were measured with: a plot that comes back with another size drops
them on its first block.

**Auto couple** (the button in Acquisition, `autocouple`) hands the sweep time and the selected plot's RBW, VBW and reference
level back to auto in one go. Auto sweep time holds eight frames of the FFT size, so it follows the FFT size and the rate;
an auto VBW is the smoothing the plot always had (10 bins for the PSD).

**Auto tune** (the button in Tuning, `t`, `autotune` in the console) tunes to the strongest signal the selected plot
shows (a live radio or a stream: a file can't be tuned). The **Measure** section of the web side panel adds a one-touch measurement (channel power, occupied bandwidth,
ACPR, emission mask, harmonics, TOI, noise, spurs, peak table, limit line) to the selected plot; the console and tk
use `marker add` / **Add marker**. A plot says `Input OVERLOAD` when the input clips, and `Limits PASS` / `FAIL` when it
has limit markers.

**Presets** keep states under a name in the user's config folder (`$PYSPECAN_PRESETS` to put them elsewhere): the
**Presets** menu on the web and in tk (save, recall, delete), `preset save|load|del|list` in the console, `SYSTem:PRESet`
and `MMEMory:STORe:PRESet` over SCPI. **Preset** itself (`preset default`, `SYSTem:PRESet` without a name) goes back to
the tuning, plots and settings pyspecan started with. **Factory layouts** (Spectrum, Spectrum and waterfall, Spectrum and
persistence, Channel measurements) come with pyspecan: they set the plots and leave the tuning alone, and their names can't be
saved over. The ten numbered **registers** hold a whole state each: *Save to register* / *Recall register* in the menu,
`register save|load|del|list n` in the console, `*SAV n` and `*RCL n` over SCPI.

## Scripts

The console's `run <file>` runs the commands in a file, one a line (`#` comments, blank lines skipped), and stops at the
first that fails, saying which line. With `wait <seconds>`, `start <ticks>`, `savestate`, `calibrate`, `report` and `export`
that is a measurement sequence: load a state, play a number of blocks, write a report. From another program, SCPI
(`--scpi`) does the same.

```
recall emc-setup.json
start 40
calibrate p1 -30
start 40
report run1.html "Run 1"
```

## From Python

The same layout from the file and from `--plot` / `--row` / `--tab` items, applied to a `PlotSet`, rearranged and saved
back:

```python
--8<-- "examples/layout.py"
```

The format is [`pyspecan.plots.layout`](../api/plots.md#pyspecan.plots.layout), the split trees
[`pyspecan.plots.tree`](../api/plots.md#pyspecan.plots.tree).
