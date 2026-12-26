"""`.python-version` pins the host venv, and with it the suite (session_hooks.PINNED_PYTHON), to
the interpreter the engine image runs: bumping either alone would test one Python and ship
another."""

import re

from session_hooks import PINNED_PYTHON
from tree_index import ROOT


def test_the_host_pin_is_the_engine_images_python():
    image = re.search(r"^FROM python:(\d+\.\d+)", (ROOT / "Dockerfile").read_text(encoding="utf-8"),
                      re.MULTILINE)
    assert image, "the Dockerfile no longer builds FROM python:<major.minor>"
    assert image.group(1) == PINNED_PYTHON, "move the image and .python-version together"
