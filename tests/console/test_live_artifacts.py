"""The live-artifact seam: third-party browser code is vendored under `vendor/`, pinned by
sha256 in `vendor/SOURCES.md`, and served from its own `/vendor` mount — never from `static/`,
the tree whose modules the console loads in its own origin — while the `charts` setting adds one
prompt line teaching the form and changes no rendering, so an old transcript reads the same.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from helpers import run_context, server_config
from rsched.engine.finish import runrecord
from rsched.engine.prompt.capabilities import capabilities_digest

REPO = Path(__file__).resolve().parents[2]
VENDOR = REPO / "vendor"
STATIC = REPO / "static"
SOURCES = VENDOR / "SOURCES.md"
#: one table row of the pin file: path, version, bytes, sha256, url
ROW = re.compile(r"^\|\s*([\w./-]+)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|\s*([0-9a-f]{64})\s*\|"
                 r"\s*(\S+)\s*\|$", re.MULTILINE)


def _pins() -> list[tuple[str, str, int, str, str]]:
    rows = [(m.group(1), m.group(2), int(m.group(3)), m.group(4), m.group(5))
            for m in ROW.finditer(SOURCES.read_text(encoding="utf-8"))]
    assert rows, f"{SOURCES.name} names no vendored file — the pin table is the inventory"
    return rows


def test_every_vendored_file_matches_its_pinned_hash():
    """The pin is the review: bytes nobody hashed are bytes nobody checked. A swap of a
    vendored bundle — or a fetch that never happened — reds here rather than at a reader's
    browser.
    """
    for rel, _version, size, digest, url in _pins():
        path = VENDOR / rel
        assert path.is_file(), (
            f"vendor/{rel} is pinned in {SOURCES.name} but absent — fetch it from {url} and "
            f"verify sha256 {digest} before committing the bytes")
        data = path.read_bytes()
        assert len(data) == size, f"vendor/{rel}: {len(data)} bytes against a pinned {size}"
        assert hashlib.sha256(data).hexdigest() == digest, (
            f"vendor/{rel} does not match its pinned sha256 — the bytes changed without the "
            f"pin changing")


def test_no_vendored_bundle_sits_in_the_consoles_own_module_tree():
    """`static/` is what the console loads in its OWN origin. Third-party code lives outside
    it and is loaded only by the sandboxed live frame, so a stray copy under static/ would put
    it one `<script src>` away from the operator's token.
    """
    for rel, *_rest in _pins():
        assert not (STATIC / rel).exists(), f"static/{rel} is a copy of a vendored bundle"
    importers = [p.relative_to(REPO).as_posix() for p in STATIC.rglob("*.js")
                 if re.search(r"""(?:import|from)\s*\(?\s*["']/vendor/""",
                              p.read_text(encoding="utf-8"))]
    assert not importers, (
        f"a static/ module imports vendored code into the console's own origin: {importers}")


def test_the_vendor_mount_serves_a_pinned_file(api_client):
    client, _tmp = api_client
    rel = _pins()[0][0]
    head = client.head(f"/vendor/{rel}")
    assert head.status_code == 200, (
        f"/vendor/{rel} is not served — the sandboxed frame has nothing to load")


def test_the_charts_setting_teaches_the_live_form_in_one_prompt_line(make_routine, tmp_path):
    ctx = run_context(make_routine(slug="chartson"), "20260708-070000",
                      server=server_config(libraries_home=tmp_path / "libraries"))
    ctx.routine = ctx.routine.model_copy(update={"charts": True})
    text = capabilities_digest(ctx)
    live = [line for line in text.splitlines() if "```live" in line]
    assert len(live) == 1, f"the charts line is not exactly one line: {live}"
    assert ".live.html" in live[0], "the line must name the artifact form too"


def test_a_routine_without_charts_is_told_nothing_about_them(make_routine, tmp_path):
    """Rendering is always on; the setting only decides whether the run is TAUGHT the form.
    A run that was never taught it must not read a line about it.
    """
    ctx = run_context(make_routine(slug="chartsoff"), "20260708-070000",
                      server=server_config(libraries_home=tmp_path / "libraries"))
    assert ctx.routine.charts is False, "charts is off until a user turns it on"
    assert "```live" not in capabilities_digest(ctx)


def test_charts_is_classified_as_a_behaviour_field():
    """Every RoutineConfig field is in exactly one half (tests/engine/finish/test_runrecord.py holds the
    exhaustion). `charts` changes what a run is taught it may produce, so it belongs in the
    half the config hash covers.
    """
    assert "charts" in runrecord.BEHAVIOUR
    assert "charts" not in runrecord.NOT_BEHAVIOUR
