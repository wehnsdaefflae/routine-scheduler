"""`GET /api/credential-screen`: which paths may be screened at all, and what a screen of one reports:
the names of the credentials it carries and never a value, how far the comparison reached, and
the digest of the bytes it read. `clean` is only ever said of a whole file compared with every
store.
"""

from __future__ import annotations

import hashlib
import json
import os

import pytest
import yaml

from credscreenkit import (
    ALL_VALUES,
    CENTRAL_VALUE,
    MULTILINE_VALUE,
    ROUTINE_TOKEN,
    inside_root,
    screen_one,
    screen_paths,
    seed_stores,
    seeded_client,
)
from rsched.redaction import filescreen, needles
from rsched.secrets import store as secrets
from rsched.web.system import credentials


@pytest.fixture
def stores(monkeypatch, tmp_path):
    return seed_stores(monkeypatch, tmp_path)


@pytest.fixture
def client(tmp_path, stores, make_routine):
    with seeded_client(tmp_path, make_routine) as c:
        yield c


@pytest.fixture
def inside(tmp_path):
    return inside_root(tmp_path)


def test_no_credential_value_ever_reaches_the_response(client, inside):
    """A file carrying every seeded credential is reported by NAME, and the body is free of
    all four values — asserted over the raw JSON, not over fields this test enumerates."""
    leaky = inside / "leaky.txt"
    leaky.write_text("\n".join(ALL_VALUES), encoding="utf-8")
    r = screen_paths(client, leaky)
    assert r.status_code == 200
    body = json.dumps(r.json())
    for value in ALL_VALUES:
        assert value not in body, f"a credential VALUE reached the response: {value}"


def test_the_exports_own_token_may_screen(client, inside):
    """The export runs inside a util, under the routine token."""
    clean = inside / "ordinary.txt"
    clean.write_text("nothing secret here at all", encoding="utf-8")
    assert screen_paths(client, clean, token=ROUTINE_TOKEN).status_code == 200


def test_a_synthetic_secret_in_a_routine_file_is_found_and_named(client, inside):
    """Reported under the name it is stored as."""
    leaky = inside / "config.yaml.proposed"
    leaky.write_text(f"token: {CENTRAL_VALUE}\n", encoding="utf-8")
    result = screen_one(client, leaky)
    assert result["disposition"] == "carries"
    assert any("CENTRAL_API_KEY" in name for name in result["carries"]), result


def test_a_file_without_any_stored_credential_is_clean_with_its_digest(client, inside):
    """`clean` is a real verdict, and it is bound to bytes: the digest is of exactly what was
    read, so a caller can prove it publishes the file that was screened."""
    ordinary = inside / "notes.md"
    ordinary.write_text("a note about nothing", encoding="utf-8")
    result = screen_one(client, ordinary)
    assert result["disposition"] == "clean", result
    assert result["carries"] == []
    assert result["digest"] == hashlib.sha256(ordinary.read_bytes()).hexdigest()


def test_a_short_store_value_is_never_a_needle(client, inside, stores):
    """The engine's redaction floor (8 chars) is the screen's too: masking every "true" or
    "8080" protects nothing a guess could not reach and would flag every file. It is also what
    keeps the screen from being a search oracle — no prefix of a value ever matches."""
    secrets.set_secret("TINY_KEY", "abc")
    f = inside / "mentions-abc.txt"
    f.write_text("abc appears here", encoding="utf-8")
    assert screen_one(client, f)["disposition"] == "clean"


def test_a_json_escaped_credential_is_found(client, inside):
    """A multi-line private key stored in a .json file is escaped, so a byte match over the
    verbatim spelling alone would never see it — and that file would be mirrored off-box."""
    leaky = inside / "cache.json"
    leaky.write_text(json.dumps({"pem": MULTILINE_VALUE}), encoding="utf-8")
    result = screen_one(client, leaky)
    assert result["disposition"] == "carries"
    assert any("MY_PRIVATE_KEY" in name for name in result["carries"]), result


def test_a_credential_straddling_a_chunk_boundary_is_found(client, inside, monkeypatch):
    """The failure a chunked reader has by default: a 40-byte token split across a read
    boundary is in neither chunk. The overlap is `longest needle - 1` for exactly this."""
    monkeypatch.setattr(filescreen, "CHUNK_BYTES", 64)
    leaky = inside / "straddle.bin"
    half = 64 - len(CENTRAL_VALUE) // 2
    leaky.write_bytes(b"x" * half + CENTRAL_VALUE.encode() + b"y" * 64)
    result = screen_one(client, leaky)
    assert result["disposition"] == "carries", result


def test_a_file_past_the_byte_bound_is_truncated_and_never_clean(client, inside, monkeypatch):
    """A screen must bound what it reads, and a bounded read has not seen the whole file — so
    the verdict is `unknown`, never `clean`. A mirror that published on a truncated `clean`
    would publish exactly the oversize files nothing has ever compared."""
    monkeypatch.setattr(filescreen, "MAX_SCREEN_BYTES", 128)
    big = inside / "big.bin"
    big.write_bytes(b"z" * 4096)
    result = screen_one(client, big)
    assert result["truncated"] is True
    assert result["disposition"] == "unknown"
    assert result["bytes_screened"] == 128


def test_the_bound_is_above_the_exports_own_exclusion():
    """The export skips files >= 10 MiB, so those are the ones never compared by value. A
    screen bounded BELOW that cutoff could not help with any of them."""
    assert filescreen.MAX_SCREEN_BYTES > 10 * 1024 * 1024


def test_a_file_replaced_while_it_was_read_is_reported_changed(inside, stores, monkeypatch):
    """The verdict belongs to the bytes that were hashed: called clean, a file swapped under the read
    would be published unscreened."""
    target = inside / "swapped.txt"
    target.write_text("original content here", encoding="utf-8")
    roots = (inside.parents[1].resolve(),)
    real_scan = filescreen._scan

    def swap_then_scan(fd, needles):
        out = real_scan(fd, needles)
        target.write_text(f"replaced with {CENTRAL_VALUE}", encoding="utf-8")
        return out

    monkeypatch.setattr(filescreen, "_scan", swap_then_scan)
    result = filescreen.screen(target, roots)
    assert result.changed is True
    assert result.disposition == "unknown"


def test_an_unreadable_store_makes_coverage_partial_and_forbids_clean(inside, stores,
                                                                      monkeypatch):
    """An empty finding list then means "nothing was compared", not "nothing is there"."""
    def denied(*_args, **_kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(secrets, "load_secrets", denied)
    ordinary = inside / "plain.txt"
    ordinary.write_text("nothing of note", encoding="utf-8")
    result = filescreen.screen(ordinary, (inside.parents[1].resolve(),))
    assert result.coverage == "partial"
    assert "central_store" in result.unreadable_sources
    assert result.disposition == "unknown"


def test_a_denied_store_directory_is_unreadable_not_empty(tmp_path, stores):
    """A store directory nobody can enter must count as UNREADABLE, never as empty."""
    scoped = stores / "secrets.d"
    assert scoped.is_dir()                       # seeded by the fixture, readable until now
    scoped.chmod(0o000)
    try:
        found = needles.collect(config_path=tmp_path / "config.yaml")
        assert found.read["scoped_stores"] == "unreadable", found.read
        assert found.coverage == "partial"
        assert "PermissionError" in found.denied["scoped_stores"]
        # and the readable sources are still read: one denial must not sink the rest
        assert found.read["central_store"] is True, found.read
    finally:
        scoped.chmod(0o755)


def test_a_denied_parent_of_every_store_is_unreadable_too(tmp_path, stores):
    """The coarser denial — the whole config dir hidden, which is what the util's sandbox does
    to it — must also read as unreadable rather than as a clean empty instance."""
    stores.chmod(0o000)
    try:
        found = needles.collect(config_path=tmp_path / "config.yaml")
        assert found.coverage == "partial"
        assert set(found.unreadable()) >= {"central_store", "scoped_stores",
                                             "oauth_connections"}, found.read
    finally:
        stores.chmod(0o755)


def test_the_coverage_statement_names_sources_and_no_values(client, inside):
    """The caller has to tell an empty finding list over full coverage from one over partial."""
    ordinary = inside / "plain.txt"
    ordinary.write_text("nothing of note", encoding="utf-8")
    sources = screen_paths(client, ordinary).json()["sources"]
    assert sources["coverage"] in ("full", "partial")
    assert set(sources) == {"coverage", "unreadable", "denied", "credentials_matched_against"}
    assert isinstance(sources["credentials_matched_against"], int)


WEBHOOK_VALUE = "hook-token-value-71c0de"


def _give_alpha_a_webhook(tmp_path):
    """Write a webhook trigger into routine `alpha`'s own config, as the routine page does."""
    path = tmp_path / "routines" / "alpha" / "routine.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["triggers"] = [{"id": "t-1", "type": "webhook", "token": WEBHOOK_VALUE}]
    path.write_text(yaml.safe_dump(config), encoding="utf-8")


def test_a_routines_webhook_token_is_found_in_a_screened_tree(client, inside, tmp_path):
    """The one credential the scheduler writes into a routine's own tree is a needle too: the
    batch screen sweeps the roots it screens, so a copy of the token is reported by the
    routine it belongs to."""
    _give_alpha_a_webhook(tmp_path)
    leaky = inside / "hook-url.txt"
    leaky.write_text(f"POST /api/webhooks/alpha/{WEBHOOK_VALUE}", encoding="utf-8")
    result = screen_one(client, leaky)
    assert result["disposition"] == "carries"
    assert result["carries"] == ["routine alpha's webhook token"]


def test_a_single_screen_sweeps_its_own_roots_for_webhook_tokens(stores, tmp_path, make_routine):
    """A screen that collects its own needles reads the webhook tokens of the roots it was
    given. Collected without them, the sweep looks beside the config file, finds no routine,
    and the file carrying a live token is called `clean` over `full` coverage."""
    make_routine(slug="alpha")
    _give_alpha_a_webhook(tmp_path)
    inside = inside_root(tmp_path)
    leaky = inside / "hook-url.txt"
    leaky.write_text(f"POST /api/webhooks/alpha/{WEBHOOK_VALUE}", encoding="utf-8")
    result = filescreen.screen(leaky, (inside.parents[1].resolve(),))
    assert result.disposition == "carries"
    assert result.carries == ["routine alpha's webhook token"]


def test_a_missing_path_is_unknown_and_never_absent(client, inside):
    """A discovery failure read as confirmed absence is how a mirror prunes a file nobody
    screened. A path the daemon could not open is `unknown` with its reason — never a verdict
    that something is not there."""
    result = screen_one(client, inside / "not-here.txt")
    assert result["disposition"] == "unknown"
    assert result["error"]
    assert result["carries"] == []


def test_an_unreadable_file_is_unknown_with_its_reason(client, inside):
    """Same rule for a file that exists and cannot be read: the caller must be able to tell
    'screened and clean' from 'could not look'."""
    locked = inside / "locked.txt"
    locked.write_text("x" * 20, encoding="utf-8")
    locked.chmod(0o000)
    try:
        result = screen_one(client, locked)
    finally:
        locked.chmod(0o644)
    assert result["disposition"] == "unknown"
    assert "PermissionError" in result["error"]


def test_a_batch_reads_the_stores_once_and_keeps_going_past_a_refusal(client, inside,
                                                                      tmp_path):
    """A mirror screens a file list, and one bad path in it must not cost the screening of
    every other file — nor N re-reads of every credential store."""
    good = inside / "a.txt"
    good.write_text("fine", encoding="utf-8")
    body = screen_paths(client, good, tmp_path / "outside.txt", inside / "b.txt").json()
    assert [r["path"] for r in body["screened"]] == [str(good), str(inside / "b.txt")]
    assert len(body["refused"]) == 1


def test_naming_no_path_is_a_refusal_not_an_empty_clean_report(client):
    assert screen_paths(client).status_code == 400


# ------------------------------------------------------------ which paths may be screened at all


def test_a_symlink_inside_the_roots_is_refused_rather_than_followed(client, inside):
    """O_NOFOLLOW on the final component. The target is INSIDE the roots on purpose: a link
    pointing OUT is already refused by containment, so only this case reaches the open flags —
    and a mirror would otherwise publish the link's target under the link's name.
    """
    (inside / "target.txt").write_text(CENTRAL_VALUE, encoding="utf-8")
    link = inside / "link.txt"
    link.symlink_to(inside / "target.txt")
    body = screen_paths(client, link).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["symlink"], body


def test_a_symlink_out_of_the_roots_is_refused_by_containment(client, inside, tmp_path):
    """Containment is judged on the RESOLVED path, so a link cannot smuggle an outside target
    in — and the refusal says which bound stopped it, not merely that one did."""
    (tmp_path / "outside.txt").write_text(CENTRAL_VALUE, encoding="utf-8")
    link = inside / "escape.txt"
    link.symlink_to(tmp_path / "outside.txt")
    body = screen_paths(client, link).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_path_outside_every_authorized_root_is_refused(client, tmp_path):
    outside = tmp_path / "elsewhere.txt"
    outside.write_text("x" * 20, encoding="utf-8")
    body = screen_paths(client, outside).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_dotdot_path_cannot_climb_out_of_a_root(client, inside, tmp_path):
    """The same bound against the other spelling: `..` is resolved before containment is
    judged, so a path that merely STARTS inside a root does not pass."""
    (tmp_path / "climbed.txt").write_text("x" * 20, encoding="utf-8")
    body = screen_paths(client, inside / ".." / ".." / ".." / "climbed.txt").json()
    assert [r["code"] for r in body["refused"]] == ["outside-roots"], body


def test_a_relative_path_is_refused(client):
    body = screen_paths(client, "state/notes.md").json()
    assert [r["code"] for r in body["refused"]] == ["not-absolute"], body


def test_a_fifo_is_refused_instead_of_blocking_the_daemon(client, inside):
    """A screen that blocks forever on a pipe takes the daemon's thread with it. The type check
    is on the open descriptor, not on a prior stat."""
    fifo = inside / "pipe"
    os.mkfifo(fifo)
    body = screen_paths(client, fifo).json()
    assert body["screened"] == []
    assert [r["code"] for r in body["refused"]] == ["not-a-regular-file"], body


def test_a_call_over_the_query_byte_budget_is_refused_with_the_bound_that_stopped_it(
        client, inside):
    """The list rides the query string, so the operative bound is bytes. The server's own refusal of
    an over-long request line is an opaque 400 sent before this route is reached; this one tells
    the caller how to batch."""
    # over the route's budget, and under the 64 KiB the HTTP client refuses to assemble
    long_name = "x" * 200
    many = [inside / f"{long_name}-{i}.txt" for i in range(180)]
    r = screen_paths(client, *many)
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert f"at most {credentials.MAX_QUERY_BYTES} query bytes" in detail, detail
    assert "batch on BYTES rather than on a path count" in detail, detail
    # it was not the count bound that stopped it
    assert len(many) < credentials.MAX_PATHS
    assert "paths per call" not in detail, detail


def test_the_byte_budget_leaves_room_under_the_servers_own_request_line_limit(client, inside):
    """A list this route admits must be one the server delivers: it refuses a request line over 64 KiB,
    which the method, the path and the headers share."""
    assert credentials.MAX_QUERY_BYTES < 65_536
    assert 65_536 - credentials.MAX_QUERY_BYTES >= 8 * 1024, \
        "too little headroom: a call this route admits could still be refused by the server"
    # A batch filling most of the budget is answered, not refused: the bound is usable.
    padded = "y" * 180
    paths = [inside / f"{padded}-{i}.txt" for i in range(120)]
    for p in paths:
        p.write_text(CENTRAL_VALUE, encoding="utf-8")
    r = screen_paths(client, *paths)
    assert r.status_code == 200, r.text
    sent = len(r.request.url.query)          # httpx hands the raw query back as bytes
    assert sent > credentials.MAX_QUERY_BYTES // 2, f"not a real test of the bound: {sent}"
    assert sent < credentials.MAX_QUERY_BYTES, f"over the budget, so not an admitted call: {sent}"
    assert len(r.json()["screened"]) == len(paths)


def test_a_count_over_the_path_bound_still_says_so_first(client):
    """The cheap check of the two, and the caller is told which bound it hit — asked of a call
    over BOTH bounds, so it is the order that is proven. The paths are synthetic and sized here:
    the call must stay under the 64 KiB an http client refuses a URL at, and how long pytest's
    own temp directory is would otherwise decide that."""
    over = credentials.MAX_PATHS + 1
    room = (credentials.MAX_QUERY_BYTES + 64 * 1024) // 2 // over - len("path=") - 1
    paths = [f"/{str(i).zfill(room)}.txt" for i in range(over)]
    sent = sum(len("path=") + len(p) + 1 for p in paths)
    assert credentials.MAX_QUERY_BYTES < sent < 64 * 1024, f"not over both bounds: {sent}"

    r = screen_paths(client, *paths)

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert f"at most {credentials.MAX_PATHS} paths per call" in detail, detail
