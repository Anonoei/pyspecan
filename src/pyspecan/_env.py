"""Every environment variable pyspecan reads, and what it does: docs/reference/environment.md is this list
(tools/gen_docs.py), and tests/test_docs.py fails when the code reads one that is not in it"""

VARIABLES = {
    "PYSPECAN_SERVERS": "Known pysdrlib servers when `--servers` is not given, comma or space separated. Before `PYSDRLIB_SERVERS`.",
    "PYSDRLIB_SERVERS": "pysdrlib's own list of known servers, used when neither `--servers` nor `PYSPECAN_SERVERS` is given.",
    "PYSPECAN_NO_RPPS": "Set to anything: run as if rpps were not installed (the DSP plots are left out).",
    "PYSPECAN_NO_EXTENSIONS": "Set to anything: don't load plots other packages add through the `pyspecan.plots` entry point.",
    "PYSPECAN_PRESETS": "The directory presets are kept in (default: `pyspecan/presets` under `XDG_CONFIG_HOME`).",
    "XDG_CONFIG_HOME": "Where the configuration directory is (default: `~/.config`).",
    "NO_COLOR": "Set to anything: the console view draws without colour, as `--no-color` does.",
    "NOTIFY_SOCKET": "Set by systemd for a `Type=notify` service: the web view says there when it is ready.",
}
