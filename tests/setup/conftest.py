"""What the setup tests are injected with."""

from __future__ import annotations

import pytest

from surface_builders import SurfaceRig


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """The setup surface of one routine over a library the test fills."""
    return SurfaceRig(tmp_path, monkeypatch)
