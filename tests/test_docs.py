"""The documentation: its code runs, every example is shown, every package documents itself, the llms files build

Python blocks in README.md and docs/ run here, a file's blocks in one namespace in order, unless a block holds
`# docs: skip` (it needs a capture, a radio or a display). A block that only embeds an example (`--8<--`) is the
example's, run by test_examples.py.
"""
import ast
import importlib.util
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
GENERATED = {DOCS / "api", DOCS / "reference", DOCS / "llms.txt", DOCS / "llms-full.txt"}


def pages():
    files = [ROOT / "README.md"]
    if DOCS.is_dir():
        files += sorted(p for p in DOCS.rglob("*.md") if not any(g == p or g in p.parents for g in GENERATED))
    return files


def runnable_blocks(path):
    blocks = re.findall(r"^```python\n(.*?)^```", path.read_text(encoding="utf-8"), re.S | re.M)
    return [b for b in blocks if "# docs: skip" not in b and not b.lstrip().startswith("--8<--")]


@pytest.mark.parametrize("path", [p for p in pages() if runnable_blocks(p)], ids=lambda p: str(p.relative_to(ROOT)))
def test_python_blocks_run(path, tmp_path, monkeypatch):
    blocks = runnable_blocks(path)
    monkeypatch.chdir(tmp_path) # anything a block writes lands here
    ns = {"__name__": "docs"}
    for code in blocks:
        exec(compile(code, str(path), "exec"), ns)


def test_every_example_is_shown():
    """Each file in examples/ is embedded in a guide or listed on the examples page"""
    text = "\n".join(p.read_text(encoding="utf-8") for p in pages())
    for script in sorted((ROOT / "examples").glob("*.*")):
        shown = f'--8<-- "examples/{script.name}"' in text or script.name in text
        assert shown, f"examples/{script.name} is in no guide and not on docs/examples.md"


def test_snippets_exist():
    for page in pages():
        for ref in re.findall(r'^--8<-- "([^"]+)"', page.read_text(encoding="utf-8"), re.M):
            assert (ROOT / ref).is_file(), f"{page.name} embeds {ref}, which is gone"


def test_every_package_documents_itself():
    """A public package's docstring is its documentation: no package without one"""
    for init in sorted((ROOT / "src" / "pyspecan").rglob("__init__.py")):
        rel = init.relative_to(ROOT / "src")
        if any(part.startswith("_") for part in rel.parts[:-1]):
            continue
        doc = ast.get_docstring(ast.parse(init.read_text(encoding="utf-8")))
        assert doc, f"{rel} has no docstring"


def test_gen_docs(tmp_path):
    """The generated nav in zensical.toml matches the packages, and the llms files build and stay readable in one go"""
    spec = importlib.util.spec_from_file_location("gen_docs", ROOT / "tools" / "gen_docs.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert gen.check_nav()
    gen.api_pages(tmp_path)
    assert {p.stem for p in (tmp_path / "api").glob("*.md")} == {"index", "pyspecan", *gen.ORDER}
    gen.reference_pages(tmp_path)
    cli = (tmp_path / "reference" / "cli.md").read_text(encoding="utf-8")
    for option in ("--sink", "--browse", "--path", "--tcp_port", "--host", "--no-color", "--layout", "--pulse-response"):
        assert option in cli, f"{option} is not on the command line page"
    assert str(pathlib.Path.home()) not in cli, "a default names this machine's home"
    assert "PYSPECAN_PRESETS" in (tmp_path / "reference" / "environment.md").read_text(encoding="utf-8")
    gen.llms(tmp_path)
    full = (tmp_path / "llms-full.txt").read_text(encoding="utf-8")
    assert full.startswith((ROOT / "AGENTS.md").read_text(encoding="utf-8").rstrip()[:200])
    assert "## pyspecan.plots" in full and "## pyspecan.controller.WEB.wire" in full
    assert '[plot "PSD"]' in full
    assert len(full) < 240_000, f"llms-full.txt is {len(full)} bytes: about {len(full)//4} tokens"


def test_every_environment_variable_is_listed():
    """pyspecan._env.VARIABLES names what the code reads from the environment"""
    from pyspecan._env import VARIABLES
    read = set()
    for path in (ROOT / "src" / "pyspecan").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        names = dict(re.findall(r'^([A-Z_]+_ENV) = "(\w+)"', text, re.M))
        for name in re.findall(r'(?:environ(?:\.get\(|\[)|getenv\()\s*("\w+"|[A-Z_]+_ENV)', text):
            read.add(name.strip('"') if name.startswith('"') else names[name])
        read.update(re.findall(r'"(\w+)" in os\.environ', text))
    assert read, "no variable found: the pattern is wrong"
    assert read - set(VARIABLES) == set(), "add these to pyspecan/_env.py"


def test_every_plot_is_listed():
    """The plots guide's table lists every built in plot under its category, the DSP ones in italics"""
    from pyspecan.plots import PLOTS
    rows = re.findall(r"^\| ([^|]+?) \| ([^|]+?) \|$", (DOCS / "guide" / "plots.md").read_text(encoding="utf-8"), re.M)
    listed = {name.strip(): (cat, name.strip().startswith("*")) for cat, names in rows for name in names.split(",")}
    listed = {name.strip("*"): v for name, v in listed.items()}
    for name, cls in PLOTS.items():
        if not cls.__module__.startswith("pyspecan.plots."):
            continue # an extension's
        assert name in listed, f"{name} is not in docs/guide/plots.md's table of plots"
        cat, italic = listed[name]
        assert cat == cls.about()["category"], f"{name} is listed under {cat}, its category is {cls.about()['category']}"
        assert italic == cls.__module__.startswith("pyspecan.plots.dsp."), f"{name}: italic in the table iff it needs RPPS"
