# Contributing

How pyspecan is built and how to add to it. The data path and the package map are [`pyspecan`](api/pyspecan.md); how
plots work is [`pyspecan.plots`](api/plots.md). Read them before adding a plot.

## Where documentation goes

| Kind | Home |
|---|---|
| What a package or module is and why (data path, rules, formats) | its docstring: the API pages render it |
| How to use pyspecan for a task | a guide in `docs/guide/`, embedding a script from `examples/` with `--8<-- "examples/<name>.py"` |
| A runnable, self-checking demonstration | `examples/<name>.py`, run by `tests/unit/app/test_examples.py` |
| What agents need first | `AGENTS.md`; `llms.txt` / `llms-full.txt` are generated from it and the docstrings |
| Screenshots | `media/`, made by `python tools/screenshots.py`, shown in README.md and the [gallery](gallery.md) |

Python blocks in README.md and `docs/` run in `tests/unit/policy/test_docs.py` unless they hold `# docs: skip`. `python
tools/builder.py -d` builds the site with `--strict`, so a broken snippet path or docstring cross-reference fails the
build.

## Setup and workflow

```
git clone https://github.com/Anonoei/pyspecan && cd pyspecan
python tools/builder.py -s        # pip install -e ".[dev]"
python tools/builder.py -t        # pytest
python -m playwright install chromium   # once: the browser tests (tests/unit/views/test_web_*.py) skip without it
```

`tools/builder.py -h` lists the rest: `-d` docs (API pages and llms files by `tools/gen_docs.py`, then `zensical
build` into `site/`; `zensical serve` to preview), `-b` sdist and wheel (then `twine check`), `-l` local install,
`-v M|m|p` version bump and `-u` upload (both dry runs without `-r`; upload goes to TestPyPI without it).

`pyproject.toml` is the only place that names a dependency, CI included: `dependencies` (numpy, pysdrlib), extras
`tk` (matplotlib), `web` (fastapi, uvicorn, jinja2, websockets), `dsp` (rpps), `test` (pytest, httpx, playwright,
pysdrlib's remote), `docs` (zensical, mkdocstrings-python), `dev` (all of them plus twine, build, bumpver). It also
holds the ruff rules and `[tool.bumpver]`.

Branch from `dev`, merge back into it; `main` is released.

## Repository layout

| Path | What |
|---|---|
| `src/pyspecan/` | the package; each package's `__init__.py` docstring is its documentation |
| `src/pyspecan/view/WEB/static/`, `templates/` | the web page: `app-*.js` draw frames on canvases |
| `src/build.spec` | the pyinstaller spec of the standalone executable |
| `docker/` | the release image, one built from the checkout, compose files ([Docker](guide/docker.md)) |
| `examples/` | one self-checking script per recommended usage; the guides embed them |
| `tests/` | the suite, by area in `tests/unit/`: `app`, `controller`, `plots`, `scpi`, `views` (tk, web), and `policy` (tests of the source and docs themselves: encapsulation, settings, environment variables, docs, docker) |
| `tools/` | `builder.py` (setup, tests, docs, release), `gen_docs.py` (API and reference pages, llms files), `benchmark.py` (cost of each plot; `_bench.py` keeps its baselines), `screenshots.py` (`media/`), `demo.py` (their synthetic capture) |
| `docs/` | the site: guides, gallery, examples index, this page; `docs/api/` and `docs/llms*.txt` are generated |
| `media/` | screenshots |

## Adding things

- **A plot**: a `Plot` subclass with `@plot("Name")` in `src/pyspecan/plots/`, imported in `plots/__init__.py`;
  `ABOUT` with its cost from `python tools/benchmark.py --plots <name>`. See [Extending](guide/extending.md).
- **A marker kind**: a `MarkerKind` subclass with `@marker_kind("name")` in a module of `plots/markers/` (core: the registry and `Context`, a plain
  record of what a kind may read; the order the modules are imported is the picker's order).
- **A DSP plot**: in `plots/dsp/`, on `common.DSPPlot` and the shared `Analyzer`; rpps imported inside the call. Give
  `empty_axes()` (drawn with no lock, the "why" readout is added) and `compute(sel, lk)`; `DSPPlot.render` does the rest.
- **A setting**: a `Setting` in the plot's `SETTINGS`; its key must not be a name the class uses (`@plot` refuses it).
- **A web or console command**: one handler and one row in `COMMANDS` / `SETTINGS` (`controller/commands.py`) or
  `plot_ops()` (`controller/WEB/base.py`); a view that mutates state calls the controller, never the sink or plots.
- **Measurement math**: `pyspecan.measure`, numpy only, tested in `tests/unit/plots/test_measure.py`.
- **A command line option**: in the layer it belongs to (`pyspecan.arguments`: model, ui or plots), which is the only
  one that receives it.
- **A sink**: a `Sink` subclass in `model/sink/` with its `args_*`, registered in `model/model.py`, with a panel in
  each view's controller.

## Testing

```
python -m pytest -q                       # everything; the browser tests need playwright's chromium
python -m pytest -q -n auto              # in parallel (pytest-xdist), a file to a worker: about 2.5 times faster
xvfb-run -a python -m pytest -q           # Linux without a display: test_tk needs one
PYSPECAN_NO_RPPS=1 python -m pytest -q    # without the DSP plots: everything else must work the same
ruff check src tests tools examples       # the rules are in pyproject.toml
```

Run the suite both ways when touching plots. Without playwright and a chromium the browser tests skip, so check they
ran.

## Changelog

A change a user can see gets an entry in CHANGELOG.md under the open `## Unreleased` heading, in the change that makes it. It
is written for someone upgrading, not for whoever wrote the code.

A release has these sections, in this order, leaving out those with nothing in them:

```markdown
## Unreleased

### Highlights

- The few things someone deciding whether to upgrade should know, a line each.

### Upgrading

- What to install or do to move to this release.

### Breaking

#### Radios
- Bias-T is `set:bias_t` (`--option set:bias_t=on`), not `bias_t`.

### Added

#### Spectra and spectrograms
- Sweep and EMI Scan say when a step clipped.

### Changed

#### Recording
- Record on trigger marks the trigger in the recording.

### Fixed

#### Display
- VBW smoothing bent the ends of a trace down.
```

- **One or two lines an entry.** Say what changed for the user. Measurements, causes and internals go in the commit
  message and the docstrings.
- **No new heading for a piece of work.** Put the entry under Breaking, Added, Changed or Fixed, in the `####` area that
  fits (add an area where none does). A section named after a branch or a feature scatters the breaking changes.
- **Merge into the entry that is there** when a change continues one already listed.
- **Breaking** takes every rename, removal and changed default or output, with what to use instead. No `Breaking:`
  or `Fixed:` prefixes: the section says it.
- **Fixed** is for what was wrong in a release. A fix to something still unreleased changes its entry under Added.
- **Say what is not validated** against a real signal or radio.

## CI and releases

| Workflow | When | Does |
|---|---|---|
| `tests.yml` | push to `main` / `dev`, pull requests, weekly | the suite on Python 3.10-3.15, Ubuntu and Windows; without rpps; ruff; sdist → wheel in a clean venv (with the web assets); `docker/Dockerfile.source`; the docs build. What a push already tested is not run again |
| `deploy-docs.yml` | push to `main` | `python tools/builder.py -d` (Zensical) to GitHub Pages |
| `python-publish.yml` | a GitHub release | waits for the commit's `tests.yml` run to pass, builds, checks the tag against the version, publishes to PyPI, then calls `docker-publish.yml` |
| `deploy-executable.yml` | a GitHub release | the pyinstaller executable for Linux and Windows, attached to the release once the tests passed |
| `docker-publish.yml` | the release, or by hand | builds `docker/Dockerfile` from PyPI, checks it, pushes it to ghcr.io and Docker Hub |

To release: check CHANGELOG.md's section against [Changelog](#changelog) and change its `## Unreleased` heading to
the version and date (`## 0.10.0 (2027-01-15)`); `python tools/builder.py -v p` (or `m`, `M`) previews the bump, `-r` makes it (edits `pyproject.toml` and
`src/pyspecan/__init__.py` and `docker/Dockerfile`, commits, does not tag); merge to `main`; publish a GitHub release tagged exactly `v<version>`.

pysdrlib and rpps release first: CI and `pip install pyspecan[dsp]` take them from PyPI, so the lower bounds in
`pyproject.toml` (`pysdrlib>=`, `rpps>=`) must name released versions that have everything pyspecan calls.

The version bump also writes the pyspecan version `docker/Dockerfile` installs (`[tool.bumpver.file_patterns]`;
`tests/unit/policy/test_docker.py` checks the two match). The pysdrlib it asks for is in the same file, for a release that
needs a newer one.

The standalone executable builds locally with `pip install ".[tk]" pyinstaller`, then
`pyinstaller --distpath dist --workpath build src/build.spec` and `./dist/pyspecan`.

## Conventions

- **Plots never touch a toolkit:** they return frames; views only draw frames. A plot that needs a new kind of drawing
  adds it to `pyspecan.plots.frame` and to every view.
- **Each layer gets only its own options** (`pyspecan.arguments`).
- **rpps is optional:** imported only inside `plots/dsp/` calls; everything else works with `PYSPECAN_NO_RPPS=1`.
- **Units through pysdrlib:** frequencies, rates and symbol rates are floats (Hz) read with `pysdrlib.units.parse_hz` (or a
  `units.Quantity`, `plots.parse.parse_baud`) and shown with `units.format`; there is no value class of our own.
- **I/O through pysdrlib:** file formats, radios, servers and TCP IQ are pysdrlib's; fix them there, not here.
- **No aliases:** a rename or move drops the old name and fixes the callers.
- **Tuning numbers in `pyspecan/settings.py`:** how much is kept, looked at or waited for, read where used as
  `settings.<module>.NAME`. Protocol and format constants stay beside their code. `tests/unit/policy/test_settings.py` checks both;
  `tests/unit/policy/test_encapsulation.py` that no `_private` name is imported from another module.
- **Failures are never silent:** a view shows an error in its status line, and it is printed (the logger is off by
  default).
- **Docs live with what they describe:** concepts in the package / module docstring, usage in a guide that embeds an
  example script.
