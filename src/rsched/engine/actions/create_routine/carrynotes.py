"""Carrying memory notes into the routine a conversation creates.

Creation transfers no knowledge: a new routine's notebook is empty on its first run, so a recipe
that opens by telling it to read a note — and asserts what is in it — is false exactly where it
is first read. The drafting run NAMES the notes to carry; copying a whole notebook would hand a
new routine a store of someone else's context, which is its own harm.

A note arrives with the INDEX line it had, so the new routine's digest says what it holds and
when it goes stale. Nothing here raises: a note that cannot be read is reported as not carried
and the routine is still created.
"""

from __future__ import annotations

from pathlib import Path

from rsched.engine.memory import index as memory_index

#: The notebook directory, under wherever a run's relative paths resolve.
MEM_DIRNAME = ".memory"


def requested(names: object) -> list[str]:
    """The note topics a call asks to carry: stripped, de-duplicated, order kept.

    A topic is accepted as the bare name or as the filename the digest prints (`<topic>.md`),
    because both are what a drafting run has in front of it.
    """
    if not isinstance(names, list):
        return []
    out: list[str] = []
    for raw in names:
        topic = str(raw or "").strip().removesuffix(".md").strip("/")
        if topic and topic != memory_index.FILE.removesuffix(".md") and topic not in out:
            out.append(topic)
    return out


def carry(mem_dir: Path | None, routine_dir: Path, names: list[str]) -> dict:
    """Copy each named note of `mem_dir` into `routine_dir/.memory/`, INDEX line included.

    Returns `{carried: [...], missing: [...]}` — `missing` are the names the creating run does
    not hold, which is a fact the drafting run should hear rather than a reason to refuse a
    routine the user has already approved.
    """
    if mem_dir is None:
        return {"carried": [], "missing": list(names)}
    carried: list[str] = []
    missing: list[str] = []
    for topic in names:
        source = mem_dir / f"{topic}.md"
        if not source.is_file():
            missing.append(topic)
            continue
        try:
            text = source.read_text(encoding="utf-8")
            about, meta = memory_index.entry(mem_dir, topic)
            target = routine_dir / MEM_DIRNAME
            target.mkdir(parents=True, exist_ok=True)
            (target / f"{topic}.md").write_text(text, encoding="utf-8")
            memory_index.upsert(target, topic, about or f"carried from the run that created "
                                                        f"{routine_dir.name}", meta)
        except OSError:
            missing.append(topic)
            continue
        carried.append(topic)
    return {"carried": carried, "missing": missing}


def observation_keys(result: dict) -> dict:
    """What the creation observation says about the carry — `{}` when nothing was asked for.

    The created routine's own notebook is the evidence, so the keys name the notes rather than
    claiming success in prose; `memory_notes_missing` is said plainly, because a recipe that
    cites a note nobody carried is the very thing this field exists to prevent.
    """
    carried, missing = result.get("carried") or [], result.get("missing") or []
    if not carried and not missing:
        return {}
    keys: dict = {"memory_notes_carried": carried}
    if missing:
        keys["memory_notes_missing"] = missing
        keys["memory_notes_warning"] = (
            "NOT CARRIED: " + ", ".join(missing) + ". The creating run keeps no note by that "
            "name, so the new routine's notebook does not hold it: either the recipe must not "
            "assert what it says, or write the note here first and create the routine again.")
    return keys
