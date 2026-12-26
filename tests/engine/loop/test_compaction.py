"""Compaction inside the loop: when the middle of a prompt is elided, when it is not worth it, and
what the background archive adds."""

from types import SimpleNamespace

import pytest

from helpers import run_context, transcript_events
from rsched.config import ModelRef
from rsched.core.paths import atomic_write_yaml, read_json, read_yaml
from rsched.engine.context.compaction import KEEP_HEAD_MSGS, KEEP_TAIL_MSGS
from rsched.engine.loop import historyarchive, runtime
from rsched.engine.loop.loop import EngineLoop
from rsched.engine.loop.runtime import run_routine
from rsched.engine.prompt import window
from scripted_endpoint import ScriptedRegistry, finish
from scripted_run import TS, scripted_server

#: A resolved model whose window the messages below overrun, yet wide enough that the archival
#: request itself fits: a model that cannot hold the middle skips the archive entirely.
TINY = SimpleNamespace(context_tokens=5000, max_tokens=0, name="tiny", model="tiny")


def _loop(make_routine, *, middle: int):
    """A loop holding `middle` messages between the head and the tail compaction keeps."""
    d = make_routine(slug="cmp")
    ctx = run_context(d, TS, server=scripted_server(d))
    loop = EngineLoop(ctx, "## Run flow", "instr")
    _fill(loop, middle)
    return loop


def _fill(loop, middle: int) -> None:
    loop.messages = [{"role": "user", "content": "x" * 500}
                     for _ in range(KEEP_HEAD_MSGS + KEEP_TAIL_MSGS + middle)]


def test_the_middle_is_elided_only_when_that_is_worth_a_call(make_routine, monkeypatch):
    """Head and tail are an incompressible floor, so a middle of a handful of messages, or a prompt
    that has not grown since the last archive, is left alone: each attempt costs a call over the
    whole prompt."""
    attempts = []
    monkeypatch.setattr(window.archival, "start", lambda *a, **k: attempts.append(1))
    loop = _loop(make_routine, middle=10)
    window.compact_if_needed(loop, None, TINY)
    assert attempts, "a large middle over the cap must compact"
    assert len(loop.messages) == KEEP_HEAD_MSGS + KEEP_TAIL_MSGS + 1   # head + digest + tail
    assert loop._last_compact_after > 0

    attempts.clear()
    _fill(loop, 3)
    window.compact_if_needed(loop, None, TINY)
    assert not attempts, "a tiny middle must not re-trigger compaction"

    loop._last_compact_after = 10**9   # as if the last archive already left us this size
    _fill(loop, 10)
    window.compact_if_needed(loop, None, TINY)
    assert not attempts, "no meaningful growth since the last archive"


def test_a_failed_archive_leaves_the_digest_and_no_error(make_routine, monkeypatch):
    """The deterministic digest takes the pass, so the failure is a designed degrade: its reason
    rides the neutral `compaction` event."""
    def boom(*_args, **_kwargs):
        raise RuntimeError("proxy: call timed out after 599s")

    monkeypatch.setattr(historyarchive, "archive_middle", boom)
    loop = _loop(make_routine, middle=10)
    window.compact_if_needed(loop, None, TINY)
    assert len(loop.messages) == KEEP_HEAD_MSGS + KEEP_TAIL_MSGS + 1
    window.archival.settle(loop)      # the call fails in its own thread; settling records it
    events = transcript_events(loop.ctx.run_dir)
    assert not [e for e in events if e["type"] == "error"]
    comps = [e for e in events if e["type"] == "compaction"]
    assert comps[-1]["payload"]["archival_degraded"].startswith("proxy")


def _role_registry(ep, windows):
    """A ScriptedRegistry whose catalog names resolve to per-name context windows, with the
    NAME as the model id — so the archival-model pick is visible in ep.calls."""
    class _RoleRegistry(ScriptedRegistry):
        def resolve(self, name):
            name = name or "system"
            return self.get(name), ModelRef(endpoint="scripted", model=name,
                                            context_tokens=windows.get(name, 2_000), name=name)

    return _RoleRegistry(ep)


@pytest.mark.parametrize(("tool_window", "archival_model"), [
    (500_000, "tool-model"),   # the tool_call window holds the middle → archival routed there
    (100, None),               # neither window holds it → the archive is SKIPPED, and said so
])
def test_loop_compaction_archives_middle_to_history(make_routine, scripted, monkeypatch,
                                                    tool_window, archival_model):
    """End-to-end loop compaction: a prompt past the main model's window threshold elides the
    middle to the instant digest and hands that same middle to the background archival — the
    elided middle lands as navigable files under runs/<ts>/history/, the archival call is
    routed to the tool_call model when its window fits, and the archival spend hits the run's
    books.
    """
    d = make_routine(slug=f"cmp-{(archival_model or 'none').split('-')[0]}",
                     budgets={"max_turns": 40})
    atomic_write_yaml(d / "routine.yaml", read_yaml(d / "routine.yaml") | {
        "models": {"main": "main-model", "tool_call": "tool-model"}})
    # 18 fat notes: the observations blow the prompt past every compaction gate
    # (>60% of main's 2k window, middle ≥ 8 messages, ≥ 20k chars total) by turn 19
    for i in range(18):
        (d / "state" / f"note-{i:02d}.md").write_text(
            f"note {i}\n" + ("x" * 120 + "\n") * 14, encoding="utf-8")

    replies = [{"say": f"Reading note {i}.", "kind": "read_file",
                "path": f"state/note-{i:02d}.md"} for i in range(18)]
    replies += [
        # the archival call's own prompt is its marker (its messages[0] IS the request)
        ("You are archiving", {"files": [{"name": "notes-archive",
                                          "content": "all the notes, reorganized"}],
                               "index": "- notes-archive: the archived note reads"}),
        finish(summary="compacted and finished"),
    ]
    ep = scripted(replies)
    monkeypatch.setattr(runtime, "EndpointRegistry",
                        lambda server: _role_registry(
                            ep, {"main-model": 2_000, "tool-model": tool_window}))

    status, run_dir = run_routine(d, scripted_server(d), run_ts=TS)
    events = transcript_events(run_dir)
    assert status == "ok"

    # TWO events: the instant digest the run carried on with, then the archive landing (nothing
    # waits for that call; here the run finishes first, so it settles at the finish). NINE elided,
    # not eight: `main-model`'s 2,000-token window is under the composed system prompt, so the boot
    # pass fires, finds nothing shrinkable on a fresh boot, and states the loss anyway — one
    # ENGINE NOTE, which the archival then elides with the rest.
    comps = [e["payload"] for e in events if e["type"] == "compaction"]
    if archival_model is None:
        assert len(comps) == 1
        assert comps[0]["elided_messages"] == 9 and comps[0]["archival"] == "skipped"
        assert "no available model can archive it" in comps[0]["archival_skipped"]
        assert not (run_dir / "history").exists()
        assert not [c for c in ep.calls if "You are archiving" in c["messages"][0]["content"]]
        # …and the run still carried on, on the deterministic digest alone
        final = ep.calls[-1]["messages"]
        assert len(final) == KEEP_HEAD_MSGS + 1 + KEEP_TAIL_MSGS
        assert "CONTEXT COMPACTED" in final[KEEP_HEAD_MSGS]["content"]
        return
    assert len(comps) == 2
    digest, landed = comps
    assert digest["elided_messages"] == 9 and digest["archival"] == "background"
    assert "digest_chars" in digest          # the instant tier is what the prompt got
    assert landed["mode"] == "llm-history" and landed["background"] is True
    assert landed["model"] == f"scripted/{archival_model}"
    assert landed["history_files"] == 1 and landed["elided_messages"] == 9

    hist = run_dir / "history"
    assert "notes-archive" in (hist / "INDEX.md").read_text()
    archived = list(hist.glob("t*-notes-archive.md"))
    assert len(archived) == 1
    assert archived[0].read_text().strip() == "all the notes, reorganized"

    # the archival completion went to the SELECTED model (loop.py's tool_call-vs-main pick)
    archive_calls = [c for c in ep.calls if "You are archiving" in c["messages"][0]["content"]]
    assert len(archive_calls) == 1 and archive_calls[0]["model"] == archival_model
    turn_models = {c["model"] for c in ep.calls if c not in archive_calls}
    assert turn_models == {"main-model"}

    # The final turn ran on the COMPACTED prompt: head + digest + tail. The digest is what
    # the prompt gets INSTANTLY; the pointer at the navigable index arrives as an appended
    # note when the archive lands, so the run never waits for it mid-work.
    final = ep.calls[-1]["messages"]
    assert len(final) == KEEP_HEAD_MSGS + 1 + KEEP_TAIL_MSGS
    assert "CONTEXT COMPACTED" in final[KEEP_HEAD_MSGS]["content"]
    assert "One line per elided turn" in final[KEEP_HEAD_MSGS]["content"]

    # the archival call's spend hit the books (each scripted completion bills 10 in / 5 out;
    # the archival call is one of ep.calls, so equality proves its usage was folded in). It is
    # booked when the archive LANDS, so it rides the second event, not the digest.
    st = read_json(run_dir / "status.json")
    assert st["usage"]["in"] == 10 * len(ep.calls)
    assert landed["usage"] == {"in": 10, "out": 5}
