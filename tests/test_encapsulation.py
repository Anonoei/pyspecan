"""Private names stay in their module, checked on the source (as pysdrlib and RPPS check theirs)"""
import ast
import pathlib

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "pyspecan"

PRIVATE = { # still imported across modules: only ever shorter
    "__init__.py: _internal",
    "backend/tk/theme.py: _Theme",
    "plots/sweep.py: _Spectrogram",
    "plots/tfmaps.py: _Spectrogram",
}


def test_private_names_are_not_imported():
    """A name with a leading underscore stays in the module that has it (the pysdrlib module aliases aside)"""
    bad = []
    for path in sorted(SRC.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("pyspecan")):
                bad += [f"{path.relative_to(SRC).as_posix()}: {a.name}" for a in node.names if a.name.startswith("_") and not a.name.startswith("__")]
    assert set(bad) == PRIVATE, sorted(set(bad) ^ PRIVATE)
