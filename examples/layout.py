"""Layouts: tabs of plots from a JSON file and from --plot / --row / --tab items, applied, rearranged and saved back

    python examples/layout.py

`examples/layout.json` is what "Save layout" writes and `--layout` reads: view tabs, each a split tree of plots. A
split lays its children side by side ("h") or stacked ("v"), each taking its share (`sizes`) of the split, so a PSD can
be as tall as a spectrogram and a persistence stacked beside it. Settings left out keep their defaults; linked plots
(`link`) share their level and processing settings, and `globals` (calibration) apply to every plot. Only the shown
tab's plots run.
"""
import pathlib

from pyspecan.plots import PlotSet, Source, layout, layout_from_kwargs, tree

HERE = pathlib.Path(__file__).resolve().parent

class NoModel:
    """Applying a layout reads nothing: a stand-in model is enough to build the plots"""
    samples = None
    def get_fs(self): raise RuntimeError("not read")

def outline(spec):
    """Each tab on one line: side by side joined by " | ", stacked by " / \""""
    return {t.name: tree.outline(t.root, lambda p: p.type) for t in spec.tabs}

def main():
    from_file = layout_from_kwargs({"layout": str(HERE / "layout.json")})
    from_items = layout_from_kwargs({"layout_items": [ # as the command line gives them: rows of plots, then a tab
        "PSD vbw=5 link=a marker=peak", "Spectrogram link=a", None, "Persistence show_max=on",
        ("tab", "Time"), "Scope trig_mode=roll"], "cal_db": -10})

    for name, spec in (("file", from_file), ("items", from_items)):
        print(f"{name:5}: {outline(spec)} globals={spec.globals}")
    assert outline(from_file) == {"Spectrum": "PSD | (Spectrogram / Persistence)", "Time": "Scope"}
    assert outline(from_items) == {"Main": "(PSD | Spectrogram) / Persistence", "Time": "Scope"}

    plots = PlotSet(Source(NoModel()))
    plots.apply(from_file)
    psd = next(p for _, p in plots if p.NAME == "PSD") # (plot id, plot)
    assert psd.vbw == 5 and psd.cal_db == -10 # its own setting, and the global one
    assert [plots.get(pid).NAME for pid in plots.visible()] == ["PSD", "Spectrogram", "Persistence"] # the shown tab

    pid = {p.NAME: i for i, p in plots}
    plots.move(pid["Scope"], pid["PSD"], "below")  # dock the scope under the PSD, in the PSD's tab
    plots.resize(0, [], [0.5, 0.5])                # and give both columns the same width
    assert tree.outline(plots.tabs[0].root, lambda i: plots.get(i).NAME) == \
        "(PSD / Scope) | (Spectrogram / Persistence)"
    print(layout.dumps(plots.to_spec()))           # what "Save layout" would write

if __name__ == "__main__":
    main()
