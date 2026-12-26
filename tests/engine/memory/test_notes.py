"""An action's `note` field is filed to `state/notes.md` at no turn cost: stamped with where it was
written, clipped at a cap its author is told about, and never able to fail the turn. The tail of
the file reaches the next run in its digest."""

from types import SimpleNamespace

from helpers import run_context, server_for
from rsched.engine.loop.run_context import RunContext
from rsched.engine.loop.runtime import run_routine
from rsched.engine.memory import notes
from rsched.engine.prompt.digest import state_digest
from scripted_endpoint import finish, write_file


def _ctx(make_routine, slug="noter", turn=3, phase="gather") -> RunContext:
    return run_context(make_routine(slug=slug), "20260716-180000", turn=turn, phase=phase)


def test_capture_appends_stamped_self_addressed_lines(make_routine):
    """The stamp is an address into the transcript: run, turn, phase and the action in its canonical
    rendering."""
    ctx = _ctx(make_routine)
    notes.capture(ctx, {"kind": "util", "name": "websearch", "note":
                        "portal 2's search silently caps at 20 results — paginate."})
    ctx.turn = 4
    notes.capture(ctx, {"kind": "read_file", "path": "state/x.md", "note": "second finding"})
    text = (ctx.routine.dir / "state" / "notes.md").read_text(encoding="utf-8")
    assert text.startswith("# Notes")                 # header written once
    assert text.count("# Notes") == 1
    lines = [ln for ln in text.splitlines() if ln.startswith("- ")]
    assert len(lines) == 2
    assert "[20260716-180000 · turn 3 · gather · util:websearch]" in lines[0]
    assert "paginate" in lines[0]
    assert "read_file path=state/x.md" in lines[1]


def test_capture_skips_empty_and_truncates_runaways(make_routine):
    """No note, no file."""
    ctx = _ctx(make_routine, slug="noter2")
    notes.capture(ctx, {"kind": "wait"})              # no note → no file
    assert not (ctx.routine.dir / "state" / "notes.md").exists()
    notes.capture(ctx, {"kind": "wait", "note": "x" * 900})
    text = (ctx.routine.dir / "state" / "notes.md").read_text(encoding="utf-8")
    assert "…[truncated]" in text
    assert len(text) < 700                            # 500 chars + stamp + header line


def test_a_clipped_note_tells_its_author_what_was_dropped():
    """The notice rides the observation, since refusing the action would cost the turn the field is
    meant to save. It names the length, the loss, the cap and the file the next run reads; it
    measures what `capture` files, so a note that only looks long is not called clipped."""
    kept = {"kind": "wait", "note": "x" * notes.NOTE_MAX_CHARS}
    assert notes.clip_notice(kept) == "", "a note inside the cap says nothing"
    assert notes.clip_notice({"kind": "wait"}) == "", "no note, no notice"

    clipped = notes.clip_notice({"kind": "wait", "note": "y" * 900})
    assert "900" in clipped and "400" in clipped, "it names the length AND what was dropped"
    assert str(notes.NOTE_MAX_CHARS) in clipped, "and the cap it was measured against"
    assert "notes.md" in clipped

    assert notes.clip_notice({"kind": "wait", "note": "z" * 400 + "\n" * 400}) == ""


def test_digest_carries_the_notes_tail(make_routine):
    """The last ten and not the file; with no file there is no section."""
    ctx = _ctx(make_routine, slug="noter3")
    for n in range(12):
        ctx.turn = n + 1
        notes.capture(ctx, {"kind": "wait", "note": f"finding number {n}"})
    digest = state_digest(ctx.routine.dir, [], [])
    assert "Recent notes" in digest
    assert "finding number 11" in digest              # the tail…
    assert "finding number 0" not in digest           # …not the whole file (last 10)
    other = _ctx(make_routine, slug="noter4")
    assert "Recent notes" not in state_digest(other.routine.dir, [], [])


def test_capture_never_raises(tmp_path):
    """The note is in the transcript anyway. A path the OS never sees, and a file slot that is a
    directory."""
    bogus = SimpleNamespace(routine=SimpleNamespace(dir=tmp_path / "gone" / "\0bad"),
                            run_ts="t", turn=1, phase="")
    notes.capture(bogus, {"kind": "wait", "note": "x"})   # must not raise
    blocked = tmp_path / "blocked"
    (blocked / "state" / "notes.md").mkdir(parents=True)  # the file slot is a directory
    ctx = SimpleNamespace(routine=SimpleNamespace(dir=blocked), run_ts="t", turn=1, phase="")
    notes.capture(ctx, {"kind": "wait", "note": "x"})     # must not raise either


def test_loop_files_notes_during_a_run(make_routine, scripted):
    """End to end, stamped with the live turn."""
    d = make_routine(slug="noter5")
    scripted([
        {**write_file("state/probe.txt", content="probe", say="Probing."),
         "note": "the probe write is the canary — keep it"},
        finish(),
    ])
    status, _run_dir = run_routine(d, server_for(d), run_ts="20260716-190000")
    assert status == "ok"
    text = (d / "state" / "notes.md").read_text(encoding="utf-8")
    assert "turn 1" in text
    assert "the probe write is the canary — keep it" in text
