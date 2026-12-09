"""Playwright UI harness — the REAL console (FastAPI + static frontend) served by uvicorn
on an ephemeral port, backed by fixture homes and a stub runner: no scheduler, no engine
subprocess, no LLM. Tests drive the browser against the same JS the daemon serves.
"""

from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import uvicorn
import yaml
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

import browsersource
from helpers import declare_outcome
from rsched.bootstrap import seed_libraries
from rsched.config import load_server_config
from rsched.paths import atomic_write_json
from rsched.web.app import create_app

TOKEN = "ui-test-token"
ROUTINE_TOKEN = "ui-test-routine-token"      # the read-only tier, for the token-gate tier test

_UI_DIR = Path(__file__).parent

# The compose `browser` network (docker-compose.yml) pins both addresses — DevTools rejects a
# Host header that is not an IP literal, and a fixture console the sidecar must reach cannot
# bind a loopback the sidecar does not share. They are named in the refusals below rather than
# defaulted, because they exist ONLY inside that network: a default would turn one legible
# refusal on any other box into a CDP timeout and a bind error on an address it does not have.
SIDECAR_CDP = "http://172.30.7.10:9222"
SIDECAR_BIND = "172.30.7.2"
HOW_TO_RUN = ("Run the browser suite in the `uitest` container, which has a Chromium, binds the "
              "fixture console on its own loopback (RSCHED_TEST_BIND=127.0.0.1 is set there) and "
              "keeps the suite out of the daemon's memory cgroup:\n"
              "    docker compose exec uitest /opt/rsched-venv/bin/python -m pytest -q -m ui\n"
              "To WATCH it in the `chrome` sidecar instead, run it in the engine container with "
              f"RSCHED_TEST_CDP={SIDECAR_CDP} RSCHED_TEST_BIND={SIDECAR_BIND} and the sidecar's "
              "BROWSER_CDP_TOKEN — one worker, so the memory it needs stays small.")

# One xdist work unit for the whole directory. Three workers rendering into ONE headful Chrome
# is what the rerun shield below was absorbing: measured over the release gate's own ledger,
# ~530 serial browser-test executions produced 3 reruns while every 3-worker invocation produced
# dozens, and the full 3-worker browser gate timed out at 1500 s with 38 reruns. `loadgroup`
# (switched on in tests/conftest.py whenever browser tests are selected) sends every item in
# this group to one worker: the browser suite runs serially while the fast suite spreads.
BROWSER_GROUP = "browser"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    """Mark every item under this directory: `ui`, `xdist_group`, and the rerun shield."""
    for item in items:
        item_path = getattr(item, "path", None)
        in_ui = bool(item_path) and (item_path == _UI_DIR or _UI_DIR in item_path.parents)
        if not in_ui:  # fall back to fspath for any item lacking a pathlib .path
            in_ui = str(_UI_DIR) in str(getattr(item, "fspath", ""))
        if in_ui:
            item.add_marker(pytest.mark.ui)
            if _cdp_endpoint():
                # Only a SHARED browser forces one work unit. With a browser per worker the
                # directory spreads like any other, which is the whole point of launching.
                item.add_marker(pytest.mark.xdist_group(BROWSER_GROUP))
            item.add_marker(pytest.mark.flaky(
                reruns=4, reruns_delay=2,
                rerun_except=r"sidecar .* is wedged|BROWSER_CDP_TOKEN is required|no local "
                             r"browser|from pytest-timeout"))


#: Which browser this suite drives, and why — `browsersource.py` beside this file carries the
#: reasoning and the measurement, and is imported flat (not `from .browsersource`) because
#: `tests/test_ui_harness.py` loads THIS file directly by path, where a relative import raises.
_cdp_endpoint = browsersource.cdp_endpoint


@pytest.fixture(scope="session")
def browser(playwright):
    """Attach to the shared Chrome sidecar; never launch or close a browser."""
    return browsersource.acquire(playwright, HOW_TO_RUN)


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args):
    # Trust the ephemeral certificate only in disposable test contexts.
    return {**browser_context_args, "ignore_https_errors": True}


def _test_bind_host() -> str:
    host = os.environ.get("RSCHED_TEST_BIND")
    if not host:
        pytest.fail(f"RSCHED_TEST_BIND must name the interface the browser reaches the fixture "
                    f"console on.\n"
                    f"{HOW_TO_RUN}")
    return host


class StubRunner:
    """Records fire/resume calls and answers like an idle daemon — no process is ever
    spawned. Only the part of the web layer's runner surface the browser suite reaches is
    implemented; a test that drives abort or a resume adds that method here.
    """

    def __init__(self):
        self.fired: list[tuple[str, str]] = []
        self.active: dict[str, object] = {}
        self.draining = False

    async def fire(self, cfg, *, reason: str = "schedule", brief: str = "") -> str:
        self.fired.append((cfg.slug, reason))
        return f"{cfg.slug}:20260715-120000"

    async def resume_terminal(self, cfg, ts: str | None = None, *,
                              reason: str = "resume") -> str:
        # the run page's converse path passes the run ts positionally (api_run_control.converse)
        return f"{cfg.slug}:20260715-120001"   # the wake itself is enough - nothing asserts on it

    def is_active(self, home: str, slug: str) -> bool:   # D247: keyed per home, seedable
        return (home, slug) in self.active


@dataclass
class UiHarness:
    """One live console: base URL, the fixture homes, the stub runner, and the JS-error
    collector every test asserts empty (directly or via `ui_page` teardown).
    """

    url: str
    tmp: Path
    routines: Path
    conversations: Path
    docs: Path
    runner: StubRunner
    server_cfg: object
    boot_s: float = 0.0          # how long this test's uvicorn took to accept — see the report hook
    js_errors: list[str] = field(default_factory=list)

    def routine_dir(self, slug: str) -> Path:
        return self.routines / slug

    def seed_question(self, slug: str, qid: str, question: str, *, mode: str = "deferred",
                      options: list[str] | None = None, default: str = "",
                      expires: str = "", asked: str = "20260714-070000",
                      request: list[str] | None = None,
                      extra: dict | None = None) -> Path:
        """Drop a durable decision record the way the engine files one."""
        pending = self.routines / slug / "questions" / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        record = {"qid": qid, "question": question, "mode": mode,
                  "type": "request" if request else "text",
                  "options": options or [], "default": default, "asked": asked}
        record.update({"request": list(request)} if request else {},
                      **({"expires": expires} if expires else {}), **(extra or {}))
        atomic_write_json(path := pending / f"{qid}.json", record)
        return path

    def seed_run(self, slug: str, ts: str, state: str, *, summary: str = "",
                 home: Path | None = None, question: dict | None = None,
                 usage: dict | None = None, phase: str = "", elapsed_s: int = 60) -> Path:
        run_dir = (home or self.routines) / slug / "runs" / ts
        run_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(run_dir / "status.json", {
            "run_id": f"{slug}:{ts}", "state": state, "pid": 4242, "turn": 2,
            "usage": usage or {"in": 10, "out": 4}, "elapsed_s": elapsed_s, "phase": phase,
            "question": question, "started": ts, "updated": "2026-07-15T12:00:00+00:00"})
        if summary:
            (run_dir / "result.md").write_text(summary, encoding="utf-8")
        (run_dir / "transcript.jsonl").write_text(
            f'{{"type": "header", "run_id": "{slug}:{ts}"}}\n', encoding="utf-8")
        return run_dir


def _listening_socket() -> socket.socket:
    """A bound ephemeral-port socket handed straight to uvicorn (run(sockets=[...])) -
    no close-then-rebind race like the old free-port probe had under xdist."""
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((_test_bind_host(), 0))
    return s


@pytest.fixture(scope="session")
def library_template(tmp_path_factory) -> Path:
    """The seeded library, built ONCE per xdist worker and copied per test. seed_libraries
    git-inits and commits the repo, and paying those subprocess spawns per UI test fed the
    4-core contention the flaky shield (F261) exists to absorb; a tree copy carries the
    same files AND the same .git, so per-test library commits keep working.
    """
    template = tmp_path_factory.mktemp("library-template") / "library"
    seed_libraries(template)
    return template


@pytest.fixture(scope="session")
def test_tls(tmp_path_factory):
    """Ephemeral TLS for secure-context APIs on the remote fixture origin."""
    from datetime import UTC, datetime, timedelta
    from ipaddress import ip_address

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    directory = tmp_path_factory.mktemp("ui-tls")
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test fixture")])
    now = datetime.now(UTC)
    certificate = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=1))
                   .not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([
                       x509.IPAddress(ip_address(_test_bind_host()))]), critical=False)
                   .sign(key, hashes.SHA256()))
    cert_path, key_path = directory / "cert.pem", directory / "key.pem"
    cert_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                         serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return cert_path, key_path


@pytest.fixture
def ui(tmp_path, monkeypatch, make_routine, library_template, test_tls) -> UiHarness:
    """A live console over fixture state: one routine ('uir'), the seed library
    (so conversations can materialize `converse`), a stub runner, uvicorn on an
    ephemeral port. Tears the server down after the test.
    """
    declare_outcome(make_routine(slug="uir"))
    # The generated-docs tree the Help tab reads. It is the one home that does NOT follow the
    # config file, so without this the suite reads ~/.cache and a Help assertion depends on
    # whether the machine happens to have run a build. `ui.docs` seeds it where a test wants
    # the built state; empty is what a fresh instance shows.
    docs = tmp_path / "docs-out"
    docs.mkdir()
    monkeypatch.setenv("RSCHED_DOCS_DIR", str(docs))
    library = tmp_path / "library"
    shutil.copytree(library_template, library)
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(yaml.safe_dump({
        "token": TOKEN,
        "routine_token": ROUTINE_TOKEN,
        "routines_home": str(tmp_path / "routines"),
        "conversations_home": str(tmp_path / "conversations"),
        "background_home": str(tmp_path / "background"),
        "libraries_home": str(library),
        "endpoints": {"dummy": {"kind": "openai", "base_url": "http://127.0.0.1:1/v1"}},
        "models": {"m": {"endpoint": "dummy", "model": "m"}},
        "system_model": "m",
    }), encoding="utf-8")
    (tmp_path / ".setup-complete").write_text("done\n", encoding="utf-8")
    server_cfg, problems = load_server_config(cfg_path)
    assert not problems
    app = create_app(server_cfg, with_scheduler=False)
    runner = StubRunner()
    app.state.runner = runner

    sock = _listening_socket()
    port = sock.getsockname()[1]
    cert_path, key_path = test_tls
    uv_server = uvicorn.Server(uvicorn.Config(app, host=_test_bind_host(), port=port,
                                              ssl_certfile=str(cert_path),
                                              ssl_keyfile=str(key_path), log_level="warning"))
    thread = threading.Thread(target=lambda: uv_server.run(sockets=[sock]), daemon=True)
    thread.start()
    started_at = time.monotonic()
    deadline = started_at + 15
    while not uv_server.started:
        # A failed app startup ends uvicorn with sys.exit() inside the thread: silent, and
        # `started` never flips — so without this a test waited out the whole deadline on each
        # of the rerun shield's five attempts, ~85 s, before anything said the app was broken.
        if not thread.is_alive():
            pytest.fail("uvicorn exited before accepting — its startup error is in the "
                        "captured log above")
        if time.monotonic() > deadline:
            pytest.fail("uvicorn did not start within 15s")
        time.sleep(0.05)

    yield UiHarness(url=f"https://{_test_bind_host()}:{port}", tmp=tmp_path,
                    routines=tmp_path / "routines",
                    conversations=tmp_path / "conversations",
                    docs=docs, runner=runner, server_cfg=server_cfg,
                    boot_s=time.monotonic() - started_at)

    _let_sockets_close(uv_server)
    uv_server.should_exit = True
    thread.join(timeout=10)


def _let_sockets_close(server, limit_s: float = 1.0) -> None:
    """Give the page's websockets a moment to finish closing before the server shuts down."""
    deadline = time.monotonic() + limit_s
    while time.monotonic() < deadline:
        try:
            live = [c for c in list(server.server_state.connections)
                    if type(c).__module__.startswith("uvicorn.protocols.websockets")]
        except RuntimeError:          # the loop thread changed the set mid-copy: look again
            live = [None]
        if not live:
            return
        time.sleep(0.02)


# ONE waiting ceiling for this suite — page actions, navigations and `expect()` alike.
#
# Playwright's defaults are 30 s for an action and 5 s for an `expect()`, and that split is
# backwards for a console: nothing here takes 30 s (a page renders in under two, the slowest
# whole test in a clean run is under 17), while the assertions that wait on a poll or a PATCH
# are exactly the ones that need room. A test that raised its own `expect()` to 10 s passed
# beside a neighbouring un-raised one that pierced at 5 — under the same load, on the same
# page — and a reader could not tell a regression from an author who forgot the override.
#
# 15 s is ~7x the normal render, so a contended-but-fine page has ample room while a genuinely
# broken locator is still reported in half of Playwright's default — reruns included. Raise it
# for a gate running beside live load with RSCHED_UI_TIMEOUT_MS; do not raise it per call.
ACTION_TIMEOUT_MS = int(os.environ.get("RSCHED_UI_TIMEOUT_MS") or 15_000)


@pytest.fixture(scope="session", autouse=True)
def _expect_timeout():
    """`expect()` reads a process-global default, so the ceiling is set once for the suite."""
    expect.set_options(timeout=ACTION_TIMEOUT_MS)


def until(cond: Callable[[], object], *, what: str = "condition", page: object = None,
          timeout_s: float = 10, every: float = 0.05) -> None:
    """Poll `cond` until it is truthy, or fail naming what never happened."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if cond():
            return
        if page is None:
            time.sleep(every)
        else:
            page.wait_for_timeout(every * 1000)
    pytest.fail(f"{what} did not land within {timeout_s}s")


@dataclass
class _Probe:
    """What a failing test's page can still be asked, collected while it is alive."""

    page: object
    harness: UiHarness
    inflight: dict = field(default_factory=dict)   # Request -> monotonic start


# A list rather than a single slot: a test may take a second page (a second context).
_LIVE_PROBES: list[_Probe] = []


@pytest.fixture
def ui_page(ui, page, request):
    """A signed-in page: token pre-seeded, JS errors collected. Asserts NO uncaught JS error and
    no renderer ERROR BOX (F997) — a page that throws or shows one is broken even if it renders,
    and a rerun must not pass it. A test rendering one on purpose carries `renders_errors`.
    """
    page.set_default_timeout(ACTION_TIMEOUT_MS)
    page.set_default_navigation_timeout(ACTION_TIMEOUT_MS)
    # An init script runs in EVERY frame, and the artifact viewer's sandboxed frame has no
    # storage at all: reading `localStorage` there throws, which the collector below would
    # report as the page's own error.
    page.add_init_script(f"try {{ localStorage.setItem('rsched_token', {TOKEN!r}); }} "
                         "catch { /* a sandboxed frame has no storage */ }")
    page.on("pageerror", lambda exc: ui.js_errors.append(str(exc)))

    probe = _Probe(page=page, harness=ui)
    page.on("request", lambda r: probe.inflight.__setitem__(r, time.monotonic()))
    page.on("requestfinished", lambda r: probe.inflight.pop(r, None))
    page.on("requestfailed", lambda r: probe.inflight.pop(r, None))
    _LIVE_PROBES.append(probe)

    yield page

    _LIVE_PROBES.remove(probe)
    # a handler answering after its route drops throws into the NEXT test's setup: drain here
    page.unroute_all(behavior="wait")
    assert ui.js_errors == [], f"uncaught JS errors: {ui.js_errors}"
    if request.node.get_closest_marker("renders_errors") is None:
        assert (boxes := _error_boxes(page)) == [], f"renderer error boxes on the page: {boxes}"


def _error_boxes(page) -> list[str]:
    """Every `.a2-error` on the page as `code: text`; [] once the page is gone."""
    try:
        return page.evaluate("() => [...document.querySelectorAll('.a2-error')].map("
                             "n => `${n.dataset.code || ''}: ${n.textContent.slice(0, 160)}`)")
    except PlaywrightError:
        return []


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    """Attach what the browser was doing to any browser-test failure."""
    report = yield
    if report.when == "call" and report.failed and _LIVE_PROBES:
        probe = _LIVE_PROBES[-1]
        lines = [f"fixture uvicorn accepted after {probe.harness.boot_s:.2f}s"]
        now = time.monotonic()
        waiting = sorted(((now - at, req.url) for req, at in probe.inflight.items()),
                         reverse=True)[:8]
        for age, url in waiting:
            lines.append(f"  in flight {age:6.2f}s  {url}")
        try:
            body = (probe.page.inner_text("body", timeout=2_000) or "").strip()
            lines.append(f"url: {probe.page.url}")
            lines.append(f"body[:800]:\n{body[:800]}")
        except PlaywrightError as exc:   # a closed, crashed or stuck page has nothing to tell
            lines.append(f"page unreadable: {type(exc).__name__}: {exc}")
        report.sections.append(("browser at failure", "\n".join(lines)))
    return report
