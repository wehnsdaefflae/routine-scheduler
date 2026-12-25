"""A long .memory/ note is PAGED, not elided — the route a run needs to split one (R3980)."""

from helpers import run_context, server_config
from rsched.engine.actions import executor
from rsched.engine.actions.validate import validate_action
from rsched.engine.files.readwindow import MAX_LINES
from rsched.engine.observations.render import format_observation
from rsched.engine.observations.truncation import OBS_CAP_CHARS


def _ctx(make_routine, tmp_path):
    return run_context(make_routine(slug="memp"), "20260712-070000",
                       server=server_config(libraries_home=tmp_path / "libraries"))


def _write(ctx, name, content):
    return executor.dispatch({"kind": "memory_write", "name": name,
                              "content": content, "about": "a long one"}, ctx)


def _read(ctx, name, **window):
    return executor.dispatch({"kind": "memory_read", "name": name, **window}, ctx)


def test_a_long_note_is_paged_verbatim_and_in_sequence(make_routine, tmp_path):
    """The defect: the engine ASKS a run to split a note over the advised size, and the only
    route in elided the middle — so the verbatim text an `anchor` must be copied from was
    unreachable. Every line must be obtainable, exactly as written.
    """
    ctx = _ctx(make_routine, tmp_path)
    body = "\n".join(f"line {n:04d} " + "x" * 60 for n in range(1, 801))
    _write(ctx, "huge", body)

    first = _read(ctx, "huge")
    assert first["total_lines"] == 800
    assert first["start_line"] == 1
    # the default window is the cap, and the note is longer: the observation says so
    assert first["end_line"] <= MAX_LINES
    assert "line 0001 " in first["content"]

    page = _read(ctx, "huge", start_line=400, max_lines=5)
    assert page["start_line"] == 400 and page["end_line"] == 404
    assert page["content"].splitlines() == body.splitlines()[399:404]

    tail = _read(ctx, "huge", start_line=-3)
    assert tail["content"].splitlines() == body.splitlines()[-3:]
    assert tail["start_line"] == 798 and tail["total_lines"] == 800

    # the SPAN is in the wording, so a run can tell a whole note from a first page
    assert f"of {first['total_lines']}" in format_observation(first)


def test_every_line_of_a_long_note_is_reachable_by_following_the_marker(make_routine, tmp_path):
    """Paging is only a fix if the marker's own arguments CONTINUE the read. Walking a note
    that overflows the observation cap must reconstruct it byte for byte.
    """
    ctx = _ctx(make_routine, tmp_path)
    body = "\n".join(f"{n:05d} " + "y" * 200 for n in range(1, 400))
    assert len(body) > OBS_CAP_CHARS, "fixture must overflow one observation"
    _write(ctx, "walk", body)

    seen: list[str] = []
    start = 1
    for _ in range(40):
        obs = _read(ctx, "walk", start_line=start, max_lines=MAX_LINES)
        text = obs["content"]
        if obs.get("truncated"):
            text = text[:text.rindex("\n[... ")]
        seen.extend(text.splitlines())
        if obs["end_line"] >= obs["total_lines"]:
            break
        start = obs["end_line"] + 1
    assert seen == body.splitlines()


def test_a_short_note_and_the_index_are_unchanged(make_routine, tmp_path):
    """Paging must cost the ordinary read nothing: a note under the cap still arrives whole."""
    ctx = _ctx(make_routine, tmp_path)
    _write(ctx, "small", "# quirks v2\nsecond line")
    obs = _read(ctx, "small")
    assert obs["content"] == "# quirks v2\nsecond line"
    assert obs["lines"] == 2 and obs["total_lines"] == 2 and not obs.get("truncated")
    assert "# quirks v2" in format_observation(obs)

    index = _read(ctx, "index")
    assert index["index"] and "- small.md: a long one" in index["content"]


def test_a_search_cannot_be_paged(make_routine, tmp_path):
    """A search answers with the lines that MATCHED, each carrying its number — there is no
    window onto them, so a paging field passed with one would be silently ignored and is
    refused with the reason. True of both searches: the past runs (`args` alone) and inside
    one note (`args` with a `name`, engine/memory/notegrep.py)."""
    for action in ({"args": ["gate", "red"]}, {"name": "huge", "args": ["gate"]}):
        problems = validate_action({"say": "s", "kind": "memory_read", "start_line": 20,
                                    **action})
        assert any("no window to page" in p for p in problems), problems
    assert validate_action({"say": "s", "kind": "memory_read",
                            "name": "huge", "start_line": 20}) == []


def test_a_note_read_before_paging_existed_renders_as_it_was_read():
    """An archived run's memory_read carries only `lines`; a replay renders the note it read,
    not the observation floor's one line."""
    text = format_observation({"kind": "memory_read", "name": "old", "lines": 2,
                               "content": "a\nb"})
    assert text.startswith("OBSERVATION (memory_read old.md, 2 lines):\na\nb")
