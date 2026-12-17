"""The environment is read in one place, pyspecan/_env.py, checked on the source"""
import ast
import pathlib

import pytest

from pyspecan import _env

SRC = pathlib.Path(__file__).resolve().parents[3] / "src" / "pyspecan"
READERS = {"environ", "environb", "getenv", "getenvb"}


def test_only_env_touches_the_environment():
    bad = []
    for path in sorted(SRC.rglob("*.py")):
        if path == SRC / "_env.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                found = [node.attr]
            elif isinstance(node, ast.ImportFrom) and node.module == "os":
                found = [a.name for a in node.names]
            else:
                continue
            bad += [f"{path.relative_to(SRC).as_posix()}:{node.lineno}: os.{n}" for n in found if n in READERS]
    assert bad == [], "read it with pyspecan._env.get: " + ", ".join(bad)


def test_only_a_listed_variable_is_read(monkeypatch):
    monkeypatch.setenv("PYSPECAN_NOT_LISTED", "1")
    with pytest.raises(KeyError, match="not listed"):
        _env.get("PYSPECAN_NOT_LISTED")
    monkeypatch.setenv("PYSPECAN_PRESETS", "somewhere")
    assert _env.get("PYSPECAN_PRESETS") == "somewhere"
