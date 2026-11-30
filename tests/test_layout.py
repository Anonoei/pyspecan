"""Launch layouts: --plot/--row/--tab, json files (and pyspecan 0.7's rows), PlotSet.apply / to_spec"""
import json

import pytest

from pyspecan.plots import PlotSet, Source, layout, layout_from_kwargs, tree
from pyspecan.plots.layout import LayoutSpec, PlotSpec, TabSpec, grid
from pyspecan.plots.tree import Split
from test_plots import FakeModel


def _plots():
    return PlotSet(Source(FakeModel(nfft=1024)))

def spec_of(rows, globals=None) -> LayoutSpec:
    """One tab of rows"""
    return LayoutSpec([TabSpec("Main", grid(rows))], dict(globals or {}))

def names(spec: LayoutSpec, tab=0) -> str:
    return tree.outline(spec.tabs[tab].root, lambda p: p.type)

# --- names and inline specs --- #
@pytest.mark.parametrize("given, name", [
    ("psd", "PSD"), ("power_vs_time", "Power vs Time"), ("Power vs Time", "Power vs Time"),
    ("rt spectrogram", "RT Spectrogram"), ("IQ-3D", "IQ 3D"),
])
def test_plot_names_ignore_case_spaces_and_underscores(given, name):
    assert layout.resolve_type(given) == name

def test_unknown_plot_name_lists_the_choices():
    with pytest.raises(ValueError, match="Spectrogram"):
        layout.resolve_type("spectrum")

def test_inline_rows_settings_links_and_markers():
    spec = layout.parse_inline([
        "PSD vbw=5 unit=dBm link=a marker=peak marker=channel:freq=1M,bw=200k", "spectrogram link=a", None,
        "Power vs Time history=50",
    ])
    assert [t.name for t in spec.tabs] == ["Main"]
    assert names(spec) == "(PSD | Spectrogram) / Power vs Time"
    psd, _, pvt = tree.leaves(spec.tabs[0].root)
    assert psd.settings == {"vbw": "5", "unit": "dBm"} and psd.link == "a"
    assert psd.markers == [{"kind": "peak"}, {"kind": "channel", "freq": "1M", "bw": "200k"}]
    assert pvt.settings == {"history": "50"}

def test_inline_extra_and_leading_row_breaks_make_no_empty_rows():
    spec = layout.parse_inline([None, "PSD", None, None, "FFT", None])
    assert names(spec) == "PSD / FFT"

def test_inline_tabs():
    spec = layout.parse_inline([("tab", "Spectrum"), "PSD", "FFT", ("tab", "Time"), "Scope", None, "IQ", ("tab", "Empty")])
    assert [t.name for t in spec.tabs] == ["Spectrum", "Time", "Empty"]   # a --tab before any plot names the first
    assert [names(spec, i) for i in range(3)] == ["PSD | FFT", "Scope / IQ", ""]
    layout.validate(spec)                                                   # a tab may be empty
    assert [t.name for t in layout.parse_inline(["PSD", ("tab", "B"), "FFT"]).tabs] == ["Main", "B"]
    with pytest.raises(ValueError, match="name"):
        layout.parse_inline(["PSD", ("tab", "  ")])

def test_inline_name_after_settings_is_an_error():
    with pytest.raises(ValueError, match="name has to come before"):
        layout.parse_plot("PSD vbw=5 extra")

# --- json --- #
def test_json_round_trip():
    spec = spec_of([[PlotSpec("PSD", {"vbw": 5}, "a", [{"kind": "peak", "rank": 2}]), PlotSpec("Spectrogram", link="a")],
                       [PlotSpec("Persistence", {"show_max": True})]], {"cal_db": -10.0})
    spec.tabs[0].root.sizes = [0.7, 0.3]
    spec.tabs.append(TabSpec("Scope", PlotSpec("Scope")))
    spec.active = 1
    text = layout.dumps(spec)
    d = json.loads(text)
    assert d["globals"] == {"cal_db": -10.0} and d["active"] == 1
    assert d["tabs"][0]["layout"]["split"] == "v" and d["tabs"][0]["layout"]["sizes"] == [0.7, 0.3]
    assert d["tabs"][1] == {"name": "Scope", "layout": {"type": "Scope"}}
    assert layout.loads(text) == spec

def test_json_tree_sizes_are_optional_and_normalized():
    spec = layout.loads('{"tabs": [{"name": "A", "layout": {"split": "h", "children": ['
                        '{"type": "PSD"}, {"split": "h", "sizes": [1, 3], "children": [{"type": "FFT"}, {"type": "IQ"}]}]}}]}')
    root = spec.tabs[0].root
    assert names(spec) == "PSD | FFT | IQ"   # a split in a split of its direction joins it
    assert root.sizes == pytest.approx([0.5, 0.125, 0.375])

def test_json_of_pyspecan_0_7_loads_as_one_tab():
    spec = layout.loads('{"globals": {"cal_db": -10}, "rows": [[{"type": "PSD"}, {"type": "Spectrogram"}], [{"type": "Persistence"}]]}')
    assert [t.name for t in spec.tabs] == ["Main"] and spec.globals == {"cal_db": -10}
    assert names(spec) == "(PSD | Spectrogram) / Persistence"
    assert "rows" not in layout.to_dict(spec) and "tabs" in layout.to_dict(spec)   # saved again in the current form

@pytest.mark.parametrize("doc, match", [
    ('{"tabs": [], "plots": []}', "unknown layout key"),
    ('{"tabs": [{"name": "A", "layout": {"type": "PSD", "vbw": 5}}]}', "tab 1, PSD: unknown key"),
    ('{"tabs": [{"name": "A", "layout": {"settings": {}}}]}', "\"type\""),
    ('{"tabs": [{"name": "A", "layout": {"type": "PSD", "markers": [{"rank": 1}]}}]}', "\"kind\""),
    ('{"tabs": [{"name": "A", "layout": {"split": "x", "children": [{"type": "PSD"}]}}]}', "\"h\""),
    ('{"tabs": [{"name": "A", "layout": {"split": "h", "children": []}}]}', "children"),
    ('{"tabs": [{"name": "A", "layout": {"split": "h", "sizes": [1], "children": [{"type": "PSD"}, {"type": "FFT"}]}}]}', "2 sizes"),
    ('{"tabs": [{"name": "A", "layout": {"split": "h", "sizes": [1, -1], "children": [{"type": "PSD"}, {"type": "FFT"}]}}]}', "positive"),
    ('{"tabs": [{"name": "", "layout": null}]}', "tab 1: a tab needs a name"),
    ('{"tabs": [{"name": "A", "plots": []}]}', "tab 1: unknown key"),
    ('{"tabs": [], "rows": []}', "not both"),
    ('{"active": "A", "tabs": []}', "active"),
    ('{"rows": [[{"type": "PSD", "vbw": 5}]]}', "row 1, PSD: unknown key"),
    ('{"rows": [', "not valid json"),
])
def test_json_shape_errors(doc, match):
    with pytest.raises(ValueError, match=match):
        layout.loads(doc)

# --- validation --- #
@pytest.mark.parametrize("spec, match", [
    (LayoutSpec([]), "no tabs"),
    (LayoutSpec([TabSpec("A")]), "no plots"),
    (LayoutSpec([TabSpec("A", PlotSpec("PSD"))], active=1), "active"),
    (LayoutSpec([TabSpec("A", Split("h", [PlotSpec("PSD"), PlotSpec("FFT")], [1.0]))]), "split \\[\\]: a split of 2 needs 2 sizes"),
    (spec_of([[PlotSpec("PSD", {"nope": 1})]]), "no setting 'nope'"),
    (spec_of([[PlotSpec("PSD", {"window": "square"})]]), "tab 1 \\(Main\\), plot 1 \\(PSD\\): Window"),
    (spec_of([[PlotSpec("PSD", {"cal_db": 3})]]), "globals"),
    (spec_of([[PlotSpec("PSD")]], {"vbw": 3}), "unknown global setting"),
    (spec_of([[PlotSpec("PSD", link="a"), PlotSpec("Scope", link="a")]]), "can not be linked"),
    (spec_of([[PlotSpec("PSD", link="a")], [PlotSpec("FFT", link="a")]]), "tab 1 \\(Main\\), plot 2 \\(FFT\\)"),
    (spec_of([[PlotSpec("CCDF", markers=[{"kind": "peak"}])]]), "markers"),
    (spec_of([[PlotSpec("PSD", markers=[{"kind": "peak", "bw": "1M"}])]]), "no setting 'bw'"),
    (spec_of([[PlotSpec("PSD", markers=[{"kind": "laser"}])]]), "marker kind"),
])
def test_validation_names_what_is_wrong(spec, match):
    with pytest.raises(ValueError, match=match):
        layout.validate(spec)

def test_validation_against_what_a_view_can_draw():
    with pytest.raises(ValueError, match="can not draw"):
        layout.validate(spec_of([[PlotSpec("IQ 3D")]]), plot_types=["PSD"])

# --- plotset --- #
def test_apply_builds_tabs_settings_links_and_markers():
    plots = _plots()
    plots.apply(layout.parse_inline(["PSD vbw=5 link=a marker=peak", "Spectrogram link=a", None, "Persistence show_max=on",
                                     ("tab", "Other"), "Scope"]))
    assert [t.name for t in plots.tabs] == ["Main", "Other"] and plots.active == 0
    a, b, c = tree.leaves(plots.tabs[0].root)
    assert tree.outline(plots.tabs[0].root) == f"({a} | {b}) / {c}"
    assert plots.visible() == [a, b, c] and plots.get(plots.tabs[1].root).NAME == "Scope"
    pa, pb, pc = plots.get(a), plots.get(b), plots.get(c)
    assert (pa.NAME, pb.NAME, pc.NAME) == ("PSD", "Spectrogram", "Persistence")
    assert pa.link is pb.link and pa.link is not None and pc.link is None
    assert pb.vbw == 5.0             # link values come from the first member
    assert pc.show_max is True
    assert len(pa.markers) == 1 and pa.markers is pb.markers # one shared set

def test_apply_replaces_plots_and_resets_globals():
    plots = _plots()
    plots.apply(spec_of([[PlotSpec("PSD")]], {"cal_db": -10}))
    shared = plots.globals
    old = next(iter(plots.plots))
    plots.apply(spec_of([[PlotSpec("FFT")]]))
    assert [p.NAME for _, p in plots] == ["FFT"]
    assert old not in plots.plots     # fresh ids
    assert plots.globals is shared and plots.globals["cal_db"] == 0.0

def test_apply_is_all_or_nothing():
    plots = _plots()
    plots.apply(spec_of([[PlotSpec("PSD")]]))
    before = dict(plots.plots)
    with pytest.raises(ValueError):
        plots.apply(spec_of([[PlotSpec("FFT")], [PlotSpec("PSD", {"vbw": -1})]]))
    assert plots.plots == before

def test_to_spec_round_trips_and_keeps_only_changes():
    spec = layout.parse_inline(["PSD vbw=5 link=a marker=peak marker=delta:ref=M1", "Spectrogram link=a", None,
                                "Persistence show_max=on", "Scope trig_mode=roll"])
    spec.globals = {"ext_gain": 3.0}
    plots = _plots()
    plots.apply(spec)
    plots.resize(0, [], [0.7, 0.3])
    plots.show_tab(plots.add_tab("Spare"))
    out = plots.to_spec()
    assert [t.name for t in out.tabs] == ["Main", "Spare"] and out.active == 1 and out.tabs[1].root is None
    assert out.tabs[0].root.sizes == pytest.approx([0.7, 0.3])
    assert out.globals == {"ext_gain": 3.0}
    psd, spg, pst, scope = tree.leaves(out.tabs[0].root)
    assert psd.settings == {"vbw": 5.0} and psd.link == spg.link == "link1"
    assert [m["kind"] for m in psd.markers] == ["peak", "delta"] and spg.markers == [] # shared markers written once
    assert pst.settings == {"show_max": True} and scope.settings == {"trig_mode": "roll"}

    again = _plots()
    again.apply(layout.loads(layout.dumps(out)))
    assert again.to_spec() == out

# --- launch --- #
def test_launch_layout_sources():
    assert layout_from_kwargs({}) == layout.default()
    spec = layout_from_kwargs({"layout_items": ["FFT"], "cal_db": -3.0})
    assert names(spec) == "FFT" and spec.globals == {"cal_db": -3.0}
    with pytest.raises(ValueError, match="either"):
        layout_from_kwargs({"layout_items": ["FFT"], "layout": "x.json"})

def test_launch_from_file_with_global_flag_override(tmp_path):
    path = tmp_path / "l.json"
    path.write_text(layout.dumps(spec_of([[PlotSpec("PSD")]], {"cal_db": -10.0, "ext_gain": 2.0})))
    spec = layout_from_kwargs({"layout": str(path), "cal_db": 1.0})
    assert spec.globals == {"cal_db": 1.0, "ext_gain": 2.0}
