"""Goal b9 — IMAGE/CHECKOUT SKEW: the engine image carries no app code, so a container outlives the Dockerfile it was built from with nothing saying so, and two decided items shipped inert that way; `/api/status` now names the image the container runs so no run has to probe PATH for a binary to find out."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from rsched.web.system import imagestamp
from servers import authed_client, make_test_server

REPO = Path(__file__).resolve().parents[1]

#: A digest of the shape the module publishes, for a Dockerfile that is not this repo's.
OTHER = "sha256:0123456789ab"


@pytest.fixture
def status_of(tmp_path, monkeypatch):
    """`/api/status` from an app whose image stamp is whatever the test writes (or none)."""
    def _status(baked: str | None) -> dict:
        stamp = tmp_path / "dockerfile.sha256"
        if baked is not None:
            stamp.write_text(baked + "\n", encoding="utf-8")
        monkeypatch.setenv(imagestamp.STAMP_PATH_ENV, str(stamp))
        with authed_client(make_test_server(tmp_path)) as c:
            return c.get("/api/status").json()

    return _status


def test_status_names_the_image_the_container_runs_beside_the_checkouts_own(status_of):
    """The operator's instruction was a status line, so the served payload is the guard."""
    disk = imagestamp.digest_text((REPO / "Dockerfile").read_text(encoding="utf-8"))
    s = status_of(disk)
    assert s["image_stamp"] == disk
    assert s["image_dockerfile_digest"] == disk
    assert s["image_skew"] is False


def test_status_flags_the_skew_when_the_container_predates_the_dockerfile(status_of):
    """The condition that cost D257 and D170 their delivery: the image installs it, the running container does not have it."""
    s = status_of(OTHER)
    assert s["image_stamp"] == OTHER
    assert s["image_dockerfile_digest"] != OTHER
    assert s["image_skew"] is True


def test_a_deployment_with_no_baked_stamp_never_accuses_itself_of_skew(status_of):
    """An uncontainerized deployment, or an image built before the build stamped itself."""
    s = status_of(None)
    assert s["image_stamp"] == ""
    assert s["image_dockerfile_digest"]       # the checkout half is still known
    assert s["image_skew"] is False


def test_an_unreadable_checkout_is_unknown_rather_than_a_skew():
    """Mirrors assetskew's rule: a verdict needs BOTH facts, so one missing is never evidence."""
    assert imagestamp.disk_digest(None) == ""
    assert imagestamp.stamps_skewed(OTHER, "") is False
    assert imagestamp.stamps_skewed("", OTHER) is False
    assert imagestamp.stamps_skewed(OTHER, OTHER) is False


def test_the_stamp_path_is_fixed_and_only_a_test_may_move_it(tmp_path, monkeypatch):
    """A stale container could claim to be a fresh one if the path were settable where it runs."""
    monkeypatch.delenv(imagestamp.STAMP_PATH_ENV, raising=False)
    assert imagestamp.stamp_path() == imagestamp.STAMP_PATH
    assert imagestamp.STAMP_PATH.is_absolute()
    elsewhere = tmp_path / "elsewhere"
    monkeypatch.setenv(imagestamp.STAMP_PATH_ENV, str(elsewhere))
    assert imagestamp.stamp_path() == elsewhere


def test_the_image_stamps_a_digest_of_the_dockerfile_that_built_it():
    """Read as a file, because there is no CI and the image is built on the host — the same standard tests/test_deploy_image.py holds the rest of the build to."""
    text = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY Dockerfile /opt/rsched-image/Dockerfile" in text, (
        "the Dockerfile must be copied into the image for its digest to be over the bytes "
        "that actually built it")
    assert str(imagestamp.STAMP_PATH) in text, (
        f"the build must write {imagestamp.STAMP_PATH}, which web/system/imagestamp.py reads")
    stamping = [ln for ln in text.splitlines() if "sha256sum" in ln]
    assert stamping, "nothing in the build digests the Dockerfile"
    assert any("/opt/rsched-image/Dockerfile" in ln for ln in stamping), (
        "the digest must be taken over the copy inside the image, not over a build context path")


def test_the_published_digest_is_the_short_prefixed_form_a_reader_can_compare():
    """It is read by eye in a status payload and compared for equality, never as a commitment."""
    one = imagestamp.digest_text("FROM scratch\n")
    assert re.fullmatch(r"sha256:[0-9a-f]{12}", one)
    assert one == imagestamp.digest_text("FROM scratch\n")
    assert one != imagestamp.digest_text("FROM scratch\nRUN true\n")
