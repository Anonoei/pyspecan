"""Tuning numbers live in pyspecan/settings.py, checked on the source (as pysdrlib and RPPS check theirs)"""
import ast
import pathlib
import re

import pytest

SRC = pathlib.Path(__file__).resolve().parents[3] / "src" / "pyspecan"
FILES = sorted(p for p in SRC.rglob("*.py") if p.name != "settings.py")
FIXED = { # what stays beside its code: protocols, file formats, physics and mathematics
    "controller/WEB/wire.py": "Q_STEP Q_NAN Q_MAX DEFLATED",
    "controller/vxi11.py": "*", # the whole file: the protocol's numbers
    "controller/hislip.py": "*",
    "controller/tkGUI/axes.py": "DIVS DIV_LINE", # DIV_LINE: the page's (app-core.js)
    "measure/ccdf.py": "PERCENTS", # named in the results
    "plots/instrument.py": "VERSION",
    "plots/report.py": "W H LEFT RIGHT TOP BOTTOM", # the drawing's layout
    "verify/report.py": "VERSION",
    "verify/judge.py": "K",
    "view/CUI/canvas.py": "_BITS",
    "measure/units.py": "FLOOR",
    "plots/traces.py": "FLOOR",
    "measure/audio.py": "AUDIO_RATE",
    "plots/dsp/decode.py": "EPOCH_PLAUSIBLE",
    "measure/noisefigure.py": "MIN_Y",
    "measure/bearing.py": "C",
    "measure/crossdelay.py": "C",
    "measure/network.py": "C",
    "measure/limits.py": "M",
}


def _constants(tree):
    """Names of the module's constants that are numbers written out (literals and arithmetic over them)"""
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            targets = [t for x in targets for t in (x.elts if isinstance(x, ast.Tuple) else [x])] # A, B = 1, 2
            names = [t.id for t in targets if isinstance(t, ast.Name) and re.fullmatch(r"_?[A-Z][A-Z0-9_]*", t.id)]
            plain = not any(isinstance(s, (ast.Call, ast.Name, ast.Dict, ast.Set, ast.List, ast.Lambda))
                            or (isinstance(s, ast.Constant) and not isinstance(s.value, (int, float))) for s in ast.walk(node.value))
            if plain:
                yield from names


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(SRC).as_posix())
def test_numbers_are_settings_or_fixed(path):
    rel = path.relative_to(SRC).as_posix()
    found = set(_constants(ast.parse(path.read_text(encoding="utf-8"))))
    if FIXED.get(rel) == "*":
        return
    fixed = set(FIXED.get(rel, "").split())
    assert not found - fixed, f"{rel}: {sorted(found - fixed)} belong in pyspecan/settings.py (or, never to be tuned, in FIXED here)"
    assert not fixed - found, f"{rel}: {sorted(fixed - found)} are gone: take them out of FIXED"


def from_settings(path, node):
    """Whether `node` imports names from pyspecan/settings.py (plots/settings.py is another module)"""
    if node.level:
        where = path.parents[node.level - 1].joinpath(*(node.module or "").split("."))
    elif (node.module or "").startswith("pyspecan."):
        where = SRC.joinpath(*node.module.split(".")[1:])
    else:
        return False
    return where == SRC / "settings"


@pytest.mark.parametrize("path", sorted(SRC.rglob("*.py")), ids=lambda p: p.relative_to(SRC).as_posix())
def test_settings_are_read_through_the_module(path):
    """A name imported out of settings.py would not follow a change made while running"""
    bad = [a.name for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(node, ast.ImportFrom)
           and from_settings(path, node) for a in node.names]
    assert not bad, f"{path.relative_to(SRC)} imports {bad} out of settings: import the module"


def test_settings_import_nothing():
    tree = ast.parse((SRC / "settings.py").read_text(encoding="utf-8"))
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
