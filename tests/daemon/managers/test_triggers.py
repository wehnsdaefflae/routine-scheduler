"""Event triggers: the canonical config shape (validate_triggers), the durable event
spool, and the TriggerManager's coalesce/cooldown/fire pass. FakeRunner mirrors
tests/daemon/background/test_detached.py — on-disk fixtures, no subprocess, asyncio_mode=auto."""

import pytest
import yaml

from helpers import tmp_server
from rsched.config import load_routine
from rsched.core.ids import now_iso
from rsched.core.paths import read_json
from rsched.daemon.managers.triggers import TriggerManager, _event_text
from rsched.runs import registry
from rsched.scheduling import triggers
from run_builders import FakeRunner

WEBHOOK = {"id": "t-aaaa1111", "type": "webhook", "token": "tok-" + "a" * 28,
           "cooldown_s": 0}


def _routine(server, slug="webby", *, trig=None, enabled=True):
    d = server.routines_home / slug
    (d / "inbox").mkdir(parents=True, exist_ok=True)
    (d / "main.md").write_text("# main\n", encoding="utf-8")
    (d / "routine.yaml").write_text(yaml.safe_dump({
        "slug": slug, "name": slug, "enabled": enabled,
        "description": "webhook test routine",
        "schedule": {"cron": "", "tz": "Europe/Berlin"},
        **({"triggers": trig} if trig is not None else {}),
    }), encoding="utf-8")
    return d


# -- config shape -----------------------------------------------------------------------


def test_validate_triggers_passthrough_and_defaults():
    entry = {"id": "t-1", "type": "webhook", "token": "s3cret", "note": "keep-me"}
    out, problems = triggers.validate_triggers([entry])
    assert problems == []
    assert out[0]["note"] == "keep-me"                       # per-type keys pass verbatim
    assert out[0]["cooldown_s"] == triggers.DEFAULT_COOLDOWN_S  # default filled in
    assert triggers.validate_triggers(None) == ([], [])


def test_validate_triggers_reports_and_drops_invalid():
    out, problems = triggers.validate_triggers("nope")
    assert out == [] and problems == ["triggers: expected a list"]
    raw = [
        "not-a-mapping",
        {"id": "t-1", "type": "carrier-pigeon"},
        {"type": "webhook", "token": "x"},                     # missing id
        {"id": "t-2", "type": "webhook"},                      # webhook without a token
        {"id": "t-3", "type": "webhook", "token": "x", "cooldown_s": -5},
        {"id": "t-3", "type": "webhook", "token": "y"},        # duplicate id
    ]
    out, problems = triggers.validate_triggers(raw)
    assert [t["id"] for t in out] == ["t-3"]
    assert out[0]["cooldown_s"] == triggers.DEFAULT_COOLDOWN_S  # junk value reset
    assert len(problems) == 6                       # one line per bad entry (incl. the reset)
    assert any("carrier-pigeon" in p for p in problems)
    assert any("missing id" in p for p in problems)
    assert any("without a token" in p for p in problems)
    assert any("duplicate id" in p for p in problems)


def test_a_type_nothing_can_fire_is_unknown_not_reserved():
    """The vocabulary holds only types that can fire. `imap` and `watch_path` were names
    reserved for watchers that were never written, and every load of a config naming one
    emitted a problem line whose only job was to say nothing fires it — so they are gone and
    such an entry is now an ordinary unknown type: reported and DROPPED, fail closed, like
    any other word a load does not know.
    """
    assert triggers.TRIGGER_TYPES == ("webhook",)
    raw = [{"id": "t-mail", "type": "imap", "host": "imap.example.org"},
           {"id": "t-drop", "type": "watch_path", "path": "~/drop"}]
    out, problems = triggers.validate_triggers(raw)
    assert out == []
    assert len(problems) == 2
    assert all("unknown type" in p for p in problems)
    assert any("'imap'" in p for p in problems) and any("'watch_path'" in p for p in problems)


def test_load_routine_canonicalizes_triggers(tmp_path):
    server = tmp_server(tmp_path)
    d = _routine(server, trig=[dict(WEBHOOK), {"id": "t-bad", "type": "webhook"}])
    cfg, problems = load_routine(d)
    assert cfg is not None
    assert [t["id"] for t in cfg.triggers] == ["t-aaaa1111"]
    assert any("without a token" in p for p in problems)


# -- the spool --------------------------------------------------------------------------


def test_spool_roundtrip(tmp_path):
    server = tmp_server(tmp_path)
    home = server.routines_home
    assert triggers.pending_events(home, "webby") == []
    assert triggers.slugs_with_events(home) == []
    p1 = triggers.write_event(home, "webby", trigger_id="t-1", payload="one",
                              content_type="text/plain", client="10.0.0.9")
    p2 = triggers.write_event(home, "webby", trigger_id="t-1", payload="two")
    assert triggers.pending_events(home, "webby") == sorted([p1, p2])
    assert triggers.slugs_with_events(home) == ["webby"]
    ev = read_json(p1)
    assert ev["payload"] == "one" and ev["trigger"] == "t-1" and ev["client"] == "10.0.0.9"
    triggers.write_state(home, "webby", {"last_fired": "x", "fires": 2})
    assert triggers.read_state(home, "webby")["fires"] == 2
    assert triggers.read_state(home, "elsewhere") == {}


def test_describe_triggers_rows(tmp_path):
    server = tmp_server(tmp_path)
    home = server.routines_home
    triggers.write_event(home, "webby", trigger_id="t-aaaa1111", payload="x")
    triggers.write_state(home, "webby", {
        "last_fired": "2026-07-17T09:00:00+00:00", "fires": 1,
        "triggers": {"t-aaaa1111": {"last_fired": "2026-07-17T09:00:00+00:00", "events": 4}}})
    imap = {"id": "t-mail", "type": "imap", "cooldown_s": 60}
    rows = triggers.describe_triggers(home, "webby", [dict(WEBHOOK), imap])
    hook, mail = rows
    assert hook["url_path"] == f"/api/webhooks/webby/{WEBHOOK['token']}"
    assert hook["last_fired"] == "2026-07-17T09:00:00+00:00"
    assert hook["events"] == 4 and hook["pending"] == 1
    assert mail["url_path"] == "" and mail["pending"] == 0
    assert triggers.describe_triggers(home, "webby", []) == []


# -- the manager ------------------------------------------------------------------------


async def test_tick_fires_once_and_injects_every_payload(tmp_path):
    server = tmp_server(tmp_path)
    d = _routine(server, trig=[dict(WEBHOOK)])
    for n in range(3):
        triggers.write_event(server.routines_home, "webby",
                             trigger_id="t-aaaa1111", payload=f"payload-{n}")
    runner = FakeRunner()
    mgr = TriggerManager(server, runner)
    await mgr.tick(registry.scan(server))
    assert runner.fired == [("webby", "trigger")]              # N events → ONE fire
    msgs = sorted((d / "inbox").glob("msg-trig-*.json"))
    assert len(msgs) == 3                                      # …but every payload lands
    texts = [read_json(m)["text"] for m in msgs]
    assert all("[webhook event]" in t for t in texts)
    assert all(f"payload-{n}" in "".join(texts) for n in range(3))
    assert all(read_json(m)["via"] == "trigger" for m in msgs)
    assert triggers.pending_events(server.routines_home, "webby") == []
    state = triggers.read_state(server.routines_home, "webby")
    assert state["fires"] == 1 and state["triggers"]["t-aaaa1111"]["events"] == 3


async def test_the_injection_goes_through_the_one_inbox_writer(tmp_path, monkeypatch):
    """F499: `messages.inbox.file_message` is the ONE writer of the msg-* shape, and `name=`
    exists for exactly the channels whose filename is a KEY. This manager hand-rolled its
    own `atomic_write_json(... / "inbox" / f"msg-trig-…")` beside it — the drift the single
    writer exists to prevent, one `ts` spelling and one uniqueness rule per endpoint."""
    from rsched.messages import inbox as inbox_mod

    server = tmp_server(tmp_path)
    d = _routine(server, slug="fresh", trig=[dict(WEBHOOK)])
    triggers.write_event(server.routines_home, "fresh", trigger_id="t-aaaa1111",
                         payload="hello")
    filed: list[dict] = []
    real = inbox_mod.file_message

    def spy(routine_dir, text, **kw):
        filed.append({"dir": routine_dir, **kw})
        return real(routine_dir, text, **kw)

    monkeypatch.setattr(inbox_mod, "file_message", spy)
    await TriggerManager(server, FakeRunner()).tick(registry.scan(server))
    assert [f["via"] for f in filed] == ["trigger"]
    assert filed[0]["name"].startswith("trig-") and filed[0]["dir"] == d
    assert len(list((d / "inbox").glob("msg-trig-*.json"))) == 1


async def test_tick_coalesces_while_active_and_draining(tmp_path):
    server = tmp_server(tmp_path)
    d = _routine(server, trig=[dict(WEBHOOK)])
    triggers.write_event(server.routines_home, "webby", trigger_id="t-aaaa1111", payload="x")
    runner = FakeRunner()
    runner.active["routines", "webby"] = "20260717-110000"
    mgr = TriggerManager(server, runner)
    catalog = registry.scan(server)
    await mgr.tick(catalog)
    assert runner.fired == []                                  # active run → event waits
    assert len(triggers.pending_events(server.routines_home, "webby")) == 1
    assert not list((d / "inbox").glob("msg-trig-*"))          # nothing injected early
    runner.active.clear()
    runner.draining = True
    await mgr.tick(catalog)
    assert runner.fired == []                                  # drain → still waits
    runner.draining = False
    await mgr.tick(catalog)
    assert runner.fired == [("webby", "trigger")]              # freed → the ONE fire


async def test_cooldown_defers_the_fire(tmp_path):
    """Cooldown is PER TRIGGER (docs/triggers.md): the trigger's OWN last-fired stamp
    gates it; a sibling trigger fires regardless of another's window."""
    server = tmp_server(tmp_path)
    _routine(server, trig=[{**WEBHOOK, "cooldown_s": 3600}])
    triggers.write_state(server.routines_home, "webby",
                         {"last_fired": now_iso(), "fires": 1,
                          "triggers": {"t-aaaa1111": {"last_fired": now_iso(), "events": 1}}})
    triggers.write_event(server.routines_home, "webby", trigger_id="t-aaaa1111", payload="x")
    runner = FakeRunner()
    mgr = TriggerManager(server, runner)
    await mgr.tick(registry.scan(server))
    assert runner.fired == []                                  # inside the window → waits
    assert len(triggers.pending_events(server.routines_home, "webby")) == 1
    # a stale per-trigger stamp outside the window releases it
    triggers.write_state(server.routines_home, "webby",
                         {"last_fired": now_iso(), "fires": 1,
                          "triggers": {"t-aaaa1111":
                                       {"last_fired": "2026-01-01T00:00:00+00:00",
                                        "events": 1}}})
    await mgr.tick(registry.scan(server))
    assert runner.fired == [("webby", "trigger")]


@pytest.mark.parametrize("row", ["broken", {"last_fired": "2026-01-01T00:00:00", "events": 1}])
async def test_a_hand_broken_ledger_row_never_silences_the_trigger(tmp_path, row):
    """The ledger is derived state: a row that is no mapping, or a stamp without an offset,
    raised on every tick, so the routine's events waited for as long as the file stood."""
    server = tmp_server(tmp_path)
    _routine(server, trig=[{**WEBHOOK, "cooldown_s": 3600}])
    triggers.write_state(server.routines_home, "webby", {"triggers": {"t-aaaa1111": row}})
    triggers.write_event(server.routines_home, "webby", trigger_id="t-aaaa1111", payload="x")
    runner = FakeRunner()
    await TriggerManager(server, runner).tick(registry.scan(server))
    assert runner.fired == [("webby", "trigger")]


async def test_cooldown_is_per_trigger_not_routine_global(tmp_path):
    """One trigger cooling must not hold a SIBLING trigger's events hostage."""
    server = tmp_server(tmp_path)
    other = {**WEBHOOK, "id": "t-bbbb2222", "token": "tok-bbbb",
             "cooldown_s": 3600}
    _routine(server, trig=[{**WEBHOOK, "cooldown_s": 3600}, other])
    triggers.write_state(server.routines_home, "webby",
                         {"last_fired": now_iso(), "fires": 1,
                          "triggers": {"t-aaaa1111": {"last_fired": now_iso(), "events": 1}}})
    triggers.write_event(server.routines_home, "webby", trigger_id="t-aaaa1111", payload="x")
    triggers.write_event(server.routines_home, "webby", trigger_id="t-bbbb2222", payload="y")
    runner = FakeRunner()
    await TriggerManager(server, runner).tick(registry.scan(server))
    assert runner.fired == [("webby", "trigger")]              # the sibling fired
    remaining = triggers.pending_events(server.routines_home, "webby")
    assert len(remaining) == 1                                 # the cooling one still spooled


async def test_stale_events_dropped(tmp_path):
    server = tmp_server(tmp_path)
    d = _routine(server, trig=[dict(WEBHOOK)])
    triggers.write_event(server.routines_home, "webby", trigger_id="t-deleted", payload="x")
    runner = FakeRunner()
    mgr = TriggerManager(server, runner)
    await mgr.tick(registry.scan(server))
    assert runner.fired == []                                  # unknown trigger → dropped
    assert triggers.pending_events(server.routines_home, "webby") == []
    assert not list((d / "inbox").glob("msg-trig-*"))
    # a disabled routine's events are dropped too (the hook already 404s new ones)
    _routine(server, slug="off", trig=[dict(WEBHOOK)], enabled=False)
    triggers.write_event(server.routines_home, "off", trigger_id="t-aaaa1111", payload="x")
    await mgr.tick(registry.scan(server))
    assert runner.fired == []
    assert triggers.pending_events(server.routines_home, "off") == []


async def test_tick_never_raises(tmp_path):
    server = tmp_server(tmp_path)
    triggers.write_event(server.routines_home, "ghost", trigger_id="t-1", payload="x")
    mgr = TriggerManager(server, FakeRunner())
    await mgr.tick({})                                         # no catalog entry → dropped, no raise


def test_event_text_shapes():
    full = _event_text({"trigger": "t-1", "ts": "2026-07-17T09:00:00+00:00",
                        "content_type": "application/json", "payload": '{"a": 1}'})
    assert full.startswith("[webhook event] trigger t-1 received 2026-07-17")
    assert "(application/json)" in full and full.endswith('{"a": 1}')
    empty = _event_text({"trigger": "t-1", "ts": "x", "payload": "  "})
    assert empty.endswith("(empty payload)")


async def test_crash_replayed_event_lands_exactly_once(tmp_path):
    """The inbox message filename is DERIVED from the spool event filename - so an event
    replayed after a crash between inject and unlink OVERWRITES its own message instead of
    duplicating it (exactly-once delivery across crashes)."""
    server = tmp_server(tmp_path)
    d = _routine(server, trig=[dict(WEBHOOK)])
    evt_path = triggers.write_event(server.routines_home, "webby",
                                    trigger_id="t-aaaa1111", payload="the-one-event")
    saved = evt_path.read_text(encoding="utf-8")
    runner = FakeRunner()
    mgr = TriggerManager(server, runner)
    await mgr.tick(registry.scan(server))
    assert len(list((d / "inbox").glob("msg-trig-*.json"))) == 1

    # crash replay: the SAME spool file reappears (inject happened, unlink did not)
    evt_path.write_text(saved, encoding="utf-8")
    runner.active.clear()                      # the fire's run has finished by now
    await mgr.tick(registry.scan(server))
    msgs = list((d / "inbox").glob("msg-trig-*.json"))
    assert len(msgs) == 1, "replay must overwrite its own message, never duplicate"
    assert "the-one-event" in read_json(msgs[0])["text"]
    assert runner.fired == [("webby", "trigger")] * 2   # it does fire again - delivery is the invariant


async def test_one_routine_that_raises_never_starves_the_rest_of_the_pass(tmp_path,
                                                                        monkeypatch):
    """The whole pass sat in one try/except, so a routine whose servicing raised on every tick
    silenced every routine after it. It is contained per item, and filed in the health stream
    once — not once per five-second tick — until it next succeeds."""
    from rsched.health.stream import HEALTH_EVENTS_FILE

    server = tmp_server(tmp_path)
    for slug in ("aaa-broken", "zzz-fine"):
        _routine(server, slug=slug, trig=[dict(WEBHOOK)])
        triggers.write_event(server.routines_home, slug, trigger_id=WEBHOOK["id"],
                             payload="work")
    runner = FakeRunner()
    mgr = TriggerManager(server, runner)
    real = mgr._service

    async def service(slug, info):
        if slug == "aaa-broken":
            raise OSError("an unreadable trigger state file")
        await real(slug, info)

    monkeypatch.setattr(mgr, "_service", service)
    catalog = registry.scan(server)
    await mgr.tick(catalog)
    await mgr.tick(catalog)
    assert runner.fired == [("zzz-fine", "trigger")]
    stream = (server.routines_home / ".control" / HEALTH_EVENTS_FILE).read_text("utf-8")
    assert stream.count('"scheduler_tick_error"') == 1 and "aaa-broken" in stream


async def test_a_retired_routine_drops_its_spooled_webhook_events(tmp_path):
    """The same rule for the webhook path, and the spool is dropped rather than held: a
    retired routine has no later run to drain it, so keeping the events would hold a spool
    open forever for a routine that is finished."""
    server = tmp_server(tmp_path)
    _routine(server, slug="webby", trig=[dict(WEBHOOK)])
    triggers.write_event(server.routines_home, "webby", trigger_id=WEBHOOK["id"],
                         payload="hello")
    catalog = registry.scan(server)
    catalog["webby"].retired = True
    runner = FakeRunner()
    await TriggerManager(server, runner).tick(catalog)
    assert runner.fired == []
    assert triggers.pending_events(server.routines_home, "webby") == []
