"""The release image (docker/Dockerfile) installs the newest release, the one PyPI has: the newest dated heading of the
CHANGELOG, not the version being worked on"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_the_release_image_installs_the_newest_release():
    released = re.search(r"^## (\d+\.\d+\.\d+) \(\d{4}-\d\d-\d\d\)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)[1]
    pinned = re.findall(r'"pyspecan\[web\]==([^"]+)"', (ROOT / "docker" / "Dockerfile").read_text(encoding="utf-8"))
    assert pinned == [released], f"docker/Dockerfile installs {pinned}: change it to the newest release, {released}"
