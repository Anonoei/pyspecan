"""The release image (docker/Dockerfile) installs the newest release, the one PyPI has: the newest dated heading of the
CHANGELOG, not the version being worked on"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_the_release_image_installs_this_version():
    version = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M)[1]
    text = (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8")
    assert re.findall(r"^ARG PYSPECAN_VERSION=(\S+)$", text, re.M) == [version], f"docker/Dockerfile's PYSPECAN_VERSION: change it to {version}"
    assert '"pyspecan[web,dsp]==$PYSPECAN_VERSION"' in text
