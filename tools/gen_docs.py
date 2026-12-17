"""Generate the parts of the documentation that come from the code: API pages and the llms files

    python tools/gen_docs.py             # writes docs/api/, docs/reference/, docs/llms.txt, docs/llms-full.txt
    python tools/gen_docs.py --check     # exits 1 if zensical.toml's nav disagrees with the packages

`python tools/builder.py -d` runs this, then `zensical build`. Zensical runs no MkDocs plugins (gen-files), so the pages that
render each package (`::: pyspecan.<pkg>`, mkdocstrings) are written here, one per top-level package; a nested package
gets its own block on its parent's page, so nothing renders twice. The source is read statically (ast, griffe): nothing
is imported, so the tk / web / rpps extras are not needed.

llms.txt (llmstxt.org) lists the pages; llms-full.txt is AGENTS.md, every public package's docstring and a one-line
signature and summary of every public class and function (with the name a plot or marker kind registers under), so an
agent can read the whole project in one file.

The reference pages are lists the code already holds: the command line from its parsers, the environment variables from
pyspecan._env. Those two import pyspecan (its base dependencies only: no extra is needed for a parser).
"""
import argparse
import ast
import contextlib
import html
import os
import pathlib
import re
import sys

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "pyspecan"
DOCS = ROOT / "docs"
SITE = "https://anonoei.github.io/pyspecan"

# Top-level packages in the order data runs through them (pyspecan, The data path), then the support packages
ORDER = ["model", "plots", "measure", "verify", "controller", "view", "backend", "utils"]


def public(name):
    return not name.startswith("_")


def packages(top=SRC):
    """Public packages directly below `top`"""
    return sorted(p for p in top.iterdir() if p.is_dir() and public(p.name) and (p / "__init__.py").exists())


def root_modules():
    """The modules of the top-level package itself (specan, arguments, config...): rendered on the pyspecan page"""
    return [f for f in sorted(SRC.glob("*.py")) if public(f.stem)]


def modname(path):
    return ".".join(path.relative_to(SRC.parent).with_suffix("").parts).removesuffix(".__init__")


def own_members(pkg):
    """What a package's own page block renders: its modules and what its __init__ defines (not nested packages)"""
    mods = [f.stem for f in sorted(pkg.glob("*.py")) if public(f.stem)]
    tree = ast.parse((pkg / "__init__.py").read_text(encoding="utf-8"))
    defs = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and public(n.name)]
    return mods + defs


def block(pkg):
    members = own_members(pkg)
    lines = [f"::: {modname(pkg / '__init__.py')}", "    options:", "      show_submodules: true"]
    lines.append("      members: " + ("[" + ", ".join(members) + "]" if members else "false"))
    out = ["\n".join(lines)]
    for sub in packages(pkg):
        out += block(sub)
    return out


def first_line(doc):
    """The first paragraph, on one line"""
    para = (doc or "").strip().split("\n\n")[0]
    return " ".join(line.strip() for line in para.split("\n"))


def first_sentence(doc):
    line = first_line(doc)
    m = re.search(r"(?<=[a-z0-9)`])\. ", line)
    return line[:m.start() + 1] if m else line


def docstring(path):
    return ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""


def named(name):
    """Front matter titling a package's page: with none, the site capitalizes the file's name ("Cui", "Pyspecan")"""
    return f"---\ntitle: {name}\n---\n\n"


def api_pages(docs=DOCS):
    tops = {p.name: p for p in packages()}
    missing = set(tops) - set(ORDER)
    if missing:
        sys.exit(f"gen_docs: add {sorted(missing)} to ORDER")
    out = docs / "api"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):
        old.unlink()
    rows = ["| Package | What it is |", "|---|---|",
            f"| [pyspecan](pyspecan.md) | {first_line(docstring(SRC / '__init__.py'))} |"]
    root = ["::: pyspecan\n    options:\n      members: false"] + [f"::: {modname(m)}" for m in root_modules()]
    (out / "pyspecan.md").write_text(named("pyspecan") + "\n\n".join(root) + "\n", encoding="utf-8")
    for name in ORDER:
        pkg = tops[name]
        (out / f"{name}.md").write_text(named(name) + "\n\n".join(block(pkg)) + "\n", encoding="utf-8")
        rows.append(f"| [pyspecan.{name}]({name}.md) | {first_line(docstring(pkg / '__init__.py'))} |")
    (out / "index.md").write_text("# API reference\n\nEvery public package, rendered from its docstrings. The data path "
                                  "and the package map are [pyspecan](pyspecan.md); how plots work is "
                                  "[pyspecan.plots](plots.md).\n\n" + "\n".join(rows) + "\n", encoding="utf-8")


# ---- reference pages

@contextlib.contextmanager
def plain_terminal():
    """argparse's help the same from any terminal, and pyspecan importable from src/"""
    saved = {k: os.environ.get(k) for k in ("COLUMNS", "NO_COLOR", "PYTHON_COLORS", "PYSPECAN_NO_EXTENSIONS")}
    os.environ.update(COLUMNS="100", NO_COLOR="1", PYTHON_COLORS="0", PYSPECAN_NO_EXTENSIONS="1")
    sys.path.insert(0, str(SRC.parent))
    try:
        yield
    finally:
        sys.path.remove(str(SRC.parent))
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def options_help(parser, dests):
    """The options of `parser` that set one of `dests`, as `--help` prints them"""
    formatter = argparse.ArgumentDefaultsHelpFormatter("pyspecan")
    formatter.add_arguments([a for a in parser._actions if a.dest in dests])
    return formatter.format_help().rstrip()


def cli_reference():
    """Every option, by what it belongs to: all of them, a sink's, a view's, the plots', and the verification commands"""
    with plain_terminal():
        from pyspecan.arguments import build_parser, define_args
        from pyspecan.config import Sink, View
        from pyspecan.verify.cli import parser as verify_parser
        everywhere = define_args()
        sinks = (Sink.FILE, Sink.LIVE, Sink.TCPIQ)
        views = (View.tkGUI, View.WEB, View.CUI)
        built = {(v, s): build_parser(v, s) for v in views for s in sinks}
        sections = [("Every run", [options_help(everywhere, {a.dest for a in everywhere._actions})])]
        for s in sinks:
            p = built[View.WEB, s]
            sections.append((f"-s {s.value}", [options_help(p, p.layers["model"])]))
        ui = {} # view -> {dest: the first parser with it}, the view's own and then what a sink adds
        for v in views:
            found = ui[v] = {}
            for s in sinks:
                p = built[v, s]
                for dest in p.layers["ui"]:
                    found.setdefault(dest, p)
        common = set.intersection(*(set(found) for found in ui.values()))
        for title, found, dests in [("Every view", ui[views[0]], common)] + [(f"-v {v.cli}", ui[v], set(ui[v]) - common) for v in views]:
            blocks = [options_help(p, {d for d in dests if found[d] is p}) for p in dict.fromkeys(found[d] for d in found if d in dests)]
            sections.append((title, blocks))
        p = built[View.WEB, Sink.FILE]
        sections.append(("Plots and layouts", [options_help(p, p.layers["plots"])]))
        top = verify_parser()
        sub = next(a for a in top._actions if isinstance(a, argparse._SubParsersAction))
        for name, command in sub.choices.items():
            command.prog = f"pyspecan {name}"
            sections.append((f"pyspecan {name}", [command.format_help().rstrip()]))
    out = ["# Command line", "", "`pyspecan [-v view] [-s sink] [options]` (or `python -m pyspecan`). `--help` shows the options "
           "of the view and sink given; this page has all of them, from the parsers themselves."]
    for title, blocks in sections:
        out += ["", f"## {title}"]
        for block in blocks:
            out += ["", "```text", block, "```"]
    return "\n".join(out) + "\n"


def environment_reference():
    with plain_terminal():
        from pyspecan._env import VARIABLES
    rows = [f"| `{name}` | {html.escape(what, quote=False)} |" for name, what in sorted(VARIABLES.items())]
    return "\n".join(["# Environment variables", "", "Every variable pyspecan reads. What pysdrlib and rpps read is in their "
                      "own documentation.", "", "| Variable | Effect |", "|---|---|", *rows]) + "\n"


def reference_pages(docs=DOCS):
    out = docs / "reference"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.md"):
        old.unlink()
    (out / "cli.md").write_text(cli_reference(), encoding="utf-8")
    (out / "environment.md").write_text(environment_reference(), encoding="utf-8")


# ---- nav

def sections():
    """The nav's lists that follow from the code"""
    return (("Reference", ["reference/cli.md", "reference/environment.md"]),
            ("API", ["api/index.md", "api/pyspecan.md"] + [f"api/{n}.md" for n in ORDER]))


def nav(section):
    """The pages zensical.toml's nav lists in a section"""
    cfg = tomllib.loads((ROOT / "zensical.toml").read_text(encoding="utf-8"))
    for entry in cfg["project"]["nav"]:
        if section in entry:
            return [p if isinstance(p, str) else next(iter(p.values())) for p in entry[section]]
    return []


def check_nav():
    ok = True
    for section, want in sections():
        if nav(section) != want:
            print(f"zensical.toml nav {section} should be:\n" + "\n".join(f'    "{p}",' for p in want))
            ok = False
    return ok


def fix_nav():
    """zensical.toml's generated lists written as they should be (a new package is a page the nav must list)"""
    path = ROOT / "zensical.toml"
    text = path.read_text(encoding="utf-8")
    for section, want in sections():
        m = re.search(r'(\{ "%s" = \[\n)(.*?)(  \] \})' % section, text, re.S)
        if m:
            text = text[:m.start(2)] + "".join(f'    "{p}",\n' for p in want) + text[m.start(3):]
    path.write_text(text, encoding="utf-8")


def signature(node):
    a = node.args
    names = [x.arg for x in a.posonlyargs + a.args if x.arg not in ("self", "cls")]
    if a.vararg:
        names.append("*" + a.vararg.arg)
    elif a.kwonlyargs:
        names.append("*")
    names += [x.arg for x in a.kwonlyargs]
    if a.kwarg:
        names.append("**" + a.kwarg.arg)
    return "(" + ", ".join(names) + ")"


def registers(node):
    """` [plot "PSD"]` for a class decorated @plot("PSD") (or @marker_kind("peak")), empty otherwise"""
    for d in node.decorator_list:
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Name) and d.func.id in ("plot", "marker_kind") \
                and d.args and isinstance(d.args[0], ast.Constant):
            return f' [{d.func.id.replace("_", " ")} "{d.args[0].value}"]'
    return ""


def summaries(path):
    """`name(args): first docstring line` for each public class and function a module defines"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for n in tree.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and public(n.name):
            if isinstance(n, ast.ClassDef):
                init = next((b for b in n.body if isinstance(b, ast.FunctionDef) and b.name == "__init__"), None)
                sig = (signature(init) if init else "") + registers(n)
            else:
                sig = signature(n)
            out.append(f"- {n.name}{sig}: {first_sentence(ast.get_docstring(n))}".rstrip(": "))
    return out


def walk(pkg):
    """Every public module of a package, the package first"""
    yield pkg / "__init__.py"
    for f in sorted(pkg.glob("*.py")):
        if public(f.stem):
            yield f
    for sub in packages(pkg):
        yield from walk(sub)


def pages():
    cfg = tomllib.loads((ROOT / "zensical.toml").read_text(encoding="utf-8"))
    def flat(items, section=""):
        for it in items:
            for title, val in it.items() if isinstance(it, dict) else [(None, it)]:
                if isinstance(val, list):
                    yield from flat(val, title)
                else:
                    yield section, title, val
    return list(flat(cfg["project"]["nav"]))


def h1(path):
    m = re.search(r"^# (.+)$", path.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else path.stem


def page_url(page):
    """The site URL of a docs page: index.md is the root, x/y.md is x/y/"""
    path = re.sub(r"(^|/)index\.md$", r"\1", page)
    return f"{SITE}/" + (path.removesuffix(".md") + "/" if path.endswith(".md") else path)


def llms(docs=DOCS):
    lines = ["# pyspecan", "", "> A spectrum and signal analyzer application in Python: web, tk and console views of samples from files, "
             "radios (pysdrlib) and TCP IQ streams. Toolkit-independent plots (`Plot` turns the shared `Source` into a "
             "`Frame`) that every view draws; layouts from the command line or JSON; DSP plots on the optional rpps. Run from the command line; also usable from Python.", "",
             f"- [llms-full.txt]({SITE}/llms-full.txt): AGENTS.md, every package docstring and every public signature in one file",
             "- [AGENTS.md](https://github.com/Anonoei/pyspecan/blob/main/AGENTS.md): orientation for agents working on the code", ""]
    groups = {}
    for sec, title, page in pages():
        if page.startswith(("api/", "reference/")): # generated: listed below
            continue
        groups.setdefault(sec or "Docs", []).append(f"- [{title or h1(DOCS / page)}]({page_url(page)})")
    for sec, items in groups.items():
        lines += ["", f"## {sec}", ""] + items
    lines += ["", "## Reference", "", f"- [Command line]({SITE}/reference/cli/): every option",
              f"- [Environment variables]({SITE}/reference/environment/)"]
    lines += ["", "## API", "", f"- [API reference]({SITE}/api/): every package, rendered from its docstrings",
              f"- [pyspecan]({SITE}/api/pyspecan/): {first_line(docstring(SRC / '__init__.py'))}"]
    for name in ORDER:
        lines.append(f"- [pyspecan.{name}]({SITE}/api/{name}/): {first_line(docstring(SRC / name / '__init__.py'))}")
    (docs / "llms.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    full = [(ROOT / "AGENTS.md").read_text(encoding="utf-8").rstrip(), "", "# Package docstrings and public API", "",
            "One section per module: the package's docstring in full, then `name(args): summary` per public class and "
            "function (`[plot \"Name\"]`: what it registers as). Module docstrings other than packages' are summarized "
            "to their first paragraph.", ""]
    mods = [SRC / "__init__.py"] + root_modules() + [m for n in ORDER for m in walk(SRC / n)]
    for path in mods:
        name = modname(path)
        doc = docstring(path)
        full.append(f"## {name}")
        full.append("")
        if path.name == "__init__.py":
            full.append(re.sub(r"^(#+) ", r"#\1 ", doc.strip(), flags=re.M))   # below this module's heading
        elif doc:
            full.append(first_line(doc))
        items = summaries(path)
        if items:
            full += [""] + items
        full.append("")
    (docs / "llms-full.txt").write_text("\n".join(full).rstrip() + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="only check zensical.toml's generated nav")
    a = ap.parse_args(argv)
    if a.check:
        sys.exit(0 if check_nav() else 1)
    api_pages()
    reference_pages()
    llms()
    if not check_nav():
        fix_nav() # (a new package: its page is listed in order)
        print("zensical.toml nav rewritten")
        if not check_nav():
            sys.exit(1)
    print(f"wrote {DOCS / 'api'}, {DOCS / 'reference'}, {DOCS / 'llms.txt'}, {DOCS / 'llms-full.txt'}")


if __name__ == "__main__":
    main()
