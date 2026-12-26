"""A routine's `inbox/` holds two record shapes, each with ONE writer that holds its invariants,
and every scanner of it names the stem it selects: a second writer drifts and is invisible at
runtime, and a scanner that excludes `answer-*` instead admits a write's in-flight temp file."""

import ast
import re

import pytest

from rsched.messages import channels
from tree_index import SRC, Parsed, over

#: The ONE writer. Everything else that needs an inbox message calls it — with `name=` for a
#: deterministic idempotency key, `extra=` for the keys one channel adds on top of that shape.
WRITER = "messages/inbox.py"

#: Building an inbox filename that starts `msg-`: `… / f"msg-{stem}.json"`, or any of the
#: hand-rolled spellings the unification removed (`f"msg-rep-{id}.json"`, `f"msg-bg-{task}.json"`,
#: `"msg-trig-…"`, `"msg-once-…"`). A READ-side existence check builds the same expression, so
#: this pattern cannot separate the two on its own — the write test looks at what is DONE with it.
#: `queued_message(` is the web layer's resolver of a queued `msg-*` file by id: writing the path
#: it returns is a rewrite of that shape, and a rewrite outside `inbox.rewrite_message` races the
#: drain — the write re-creates a message a run consumed after the resolve, delivered twice.
_MSG_PATH = re.compile(r"""["']msg-|\bqueued_message\(""")

#: Handing that path to a writer: the repo's atomic writers, plus the raw escape hatches.
_WRITE_CALL = re.compile(r"\b(atomic_write_json|atomic_write|write_text|write_bytes)\s*\(")

#: A glob whose RECEIVER is an inbox — `inbox.glob(…)`, `(routine_dir / "inbox").glob(…)`,
#: `inbox_dir.glob(…)`. Anything else in these modules (a request spool, `runs/*/result.md`,
#: `questions/pending/*.json`) is a different directory with a different contract.
_INBOX_GLOB = re.compile(
    r"""(?:\binbox\w*|["']inbox["']\s*\))\s*\.glob\(\s*f?["']([^"']+)["']\s*\)""")

#: The banned read shape: selecting inbox entries by excluding answers. Requires `inbox` in the
#: same expression, so a slug listing that merely skips dotfiles is not a hit.
_BANNED_EXCLUSION = re.compile(
    r"""inbox\w*[^\n]*?(?:startswith\(\s*["']answer-|!=\s*["']answer-)"""
    r"""|(?:startswith\(\s*["']answer-|!=\s*["']answer-)[^\n]*?inbox\w*""")


#: Every module allowed to write a file into a routine's `inbox/`, and WHY it is — one entry
#: per record shape that lives there, naming the invariants its writer is the one place to
#: hold. A NEW entry is a design decision: it says a third shape now shares that directory.
SANCTIONED_WRITERS: dict[str, str] = {
    "messages/inbox.py":
        "owns the `msg-*` shape: `file_message` validates `via` against the closed VIAS set "
        "(the delivery-policy switch three subsystems read), stamps one `ts` spelling, holds "
        "the unique-suffix rule, and `rewrite_message` edits a queued record under the "
        "drain's lock",
    "messages/answerfile.py":
        "owns the `answer-<qid>.json` shape: `answerfile.write` spells the filename from the "
        "qid, carries that qid INTO the record, stamps `ts` once, and refuses a record "
        "neither reader would consume",
}

#: An expression naming a FILE inside an inbox: `… / "inbox" / f"answer-{qid}.json"`,
#: `inbox / f"{msg_id}.json"`, `inbox_dir / f"msg-rep-{id}.json"`. The directory alone
#: (`… / "inbox"`, the receiver every scanner globs) is deliberately not a hit: this check is
#: about the files written into it, and `ledger.py` and `readmodels/items/lost_work.py` build that
#: directory to ask whether a delivery is still queued.
_INBOX_FILE = re.compile(r"""(?:["']inbox["']|\binbox\w*)\s*/\s*f?["'][^"']+["']""")

#: Binding that expression to a name — `marker = … / "inbox" / …`, or the `for path in (…)`
#: form a writer uses to correct both copies of a receipt in one loop.
_BINDING = re.compile(r"""^\s*(?:for\s+(?P<loop>\w+)\s+in|(?P<name>\w+)\s*=(?!=))""")

#: Handing a BOUND inbox path to a writer. The write sits up to a dozen lines below the
#: expression that built it (a 409 guard, the payload and its comments can stand
#: in between), so a fixed window would miss it — the name is tracked
#: instead, and reset at every `def`, because `path` is bound to something else entirely in
#: the next function of the very same module (`messages/questions._archive_answer`).
_WRITE_OF = re.compile(r"""\b(?:atomic_write_json|atomic_write)\s*\(\s*(\w+)\s*[,)]"""
                       r"""|\b(\w+)\.(?:write_text|write_bytes)\s*\(""")

_DEF = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s")


def _code_lines(text: str) -> list[tuple[int, str]]:
    """Every line that is not inside a docstring."""
    out: list[tuple[int, str]] = []
    in_doc = False
    fence = ""
    for n, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if in_doc:
            if fence in stripped:
                in_doc = False
            continue
        if stripped.startswith(('"""', "'''")):
            fence = stripped[:3]
            rest = stripped[3:]
            if not rest.endswith(fence) or not rest:
                in_doc = True
            continue
        out.append((n, line))
    return out


Lines = list[tuple[int, str]]


def _msg_writes(lines: Lines) -> list[int]:
    """Where a `msg-*` filename is built AND handed to a writer. The write is the path's USE,
    which may sit a few lines below the expression that built it."""
    return [n for i, (n, line) in enumerate(lines)
            if _MSG_PATH.search(line)
            and _WRITE_CALL.search(" ".join(text for _, text in lines[i:i + 5]))]


def _loose_scans(lines: Lines) -> list[tuple[int, str]]:
    """Where an inbox is read by anything but a `msg-`/`answer-` stem."""
    globs = [(n, f"globs `{pattern}`") for n, line in lines
             for pattern in _INBOX_GLOB.findall(line)
             if not pattern.startswith(("msg-", "answer-"))]
    return globs + [(n, "selects by EXCLUDING `answer-*`") for n, line in lines
                    if _BANNED_EXCLUSION.search(line)]


def _inbox_writes(lines: Lines) -> list[tuple[int, str]]:
    """Every line that writes a file INTO an inbox — (line, the name it wrote)."""
    found: list[tuple[int, str]] = []
    bound: set[str] = set()
    for n, line in lines:
        if _DEF.match(line):
            bound.clear()
        inbox_file = _INBOX_FILE.search(line)
        if inbox_file:
            if _WRITE_CALL.search(line):
                found.append((n, inbox_file.group(0).strip()))
            elif (binding := _BINDING.match(line)):
                bound.add(binding.group("name") or binding.group("loop"))
        found.extend((n, written)
                     for written in (m.group(1) or m.group(2)
                                     for m in _WRITE_OF.finditer(line))
                     if written in bound)
    return found


@over(SRC)
def _inbox_use(file: Parsed) -> tuple[list[int], list[tuple[int, str]], list[tuple[int, str]]]:
    lines = _code_lines(file.text)
    return _msg_writes(lines), _loose_scans(lines), _inbox_writes(lines)


def _used() -> dict[str, tuple[list[int], list[tuple[int, str]], list[tuple[int, str]]]]:
    return {path.relative_to(SRC).as_posix(): found for path, found in _inbox_use().items()}


def test_only_one_module_writes_the_msg_star_shape():
    problems = [f"src/rsched/{rel}:{n}" for rel, (writes, _, _) in _used().items()
                if rel != WRITER for n in writes]
    assert not problems, (
        "a `msg-*` inbox filename is built and written outside `messages.inbox.file_message`, the "
        "ONE writer of that shape. Call it with `name='<deterministic-key>'` when the filename is "
        "an idempotency key, or without for the unique `msg-<ts>-<rand>` form; an in-place edit "
        "of a queued one goes through `inbox.rewrite_message`:\n" + "\n".join(problems))


def test_every_inbox_scanner_names_the_one_writers_stem():
    problems = [f"src/rsched/{rel}:{n}: {what}" for rel, (_, scans, _) in _used().items()
                for n, what in scans]
    assert not problems, (
        "an inbox scanner that does not select `msg-*.json` (or `answer-*`) by its stem reads an "
        "in-flight `.msg-….json.XXXX.tmp`, which the drain then renames into consumed/, so the "
        "writer's own replace() fails and the message is lost:\n" + "\n".join(problems))


def test_only_the_sanctioned_writers_write_into_a_routines_inbox():
    """The defect is the EXISTENCE of a hand-rolled write site — no exercise of the right one can
    see it — and its cost is drift per endpoint: a `ts` of its own, a missing `qid`."""
    problems = [f"src/rsched/{rel}:{n}: writes `{what}`" for rel, (_, _, writes) in _used().items()
                if rel not in SANCTIONED_WRITERS for n, what in writes]
    assert not problems, (
        "a file is written into a routine's inbox/ directly. Call `answerfile.write(routine_dir, "
        "qid, payload)` to file an answer (`answerfile.update` to correct a queued one), and "
        "`messages.inbox.file_message(...)` for the `msg-*` shape. A genuinely new record shape "
        "is a new entry in SANCTIONED_WRITERS WITH its reason:\n" + "\n".join(problems))


@pytest.mark.parametrize(("source", "caught"), [
    (('path = d / "inbox" / f"msg-rep-{i}.json"\nif path.exists():\n    return\n'
     "atomic_write_json(path, row)"), (True, False, True)),
    ("path = queued_message(d, mid)\natomic_write_json(path, row)", (True, False, False)),
    ('for path in (inbox / f"answer-{q}.json", kept):\n    path.write_text(text)',
     (False, False, True)),
    ('for f in inbox.glob("*.json"):\n    read(f)', (False, True, False)),
    ('rows = [p for p in inbox.iterdir() if not p.name.startswith("answer-")]',
     (False, True, False)),
    ('queued = (d / "inbox" / f"msg-{i}.json").exists()', (False, False, False)),
    ('for f in inbox.glob("msg-*.json"):\n    read(f)', (False, False, False)),
    ('path = inbox / f"answer-{q}.json"\ndef other():\n    path.write_text(text)',
     (False, False, False)),
    ('"""Writes inbox / "msg-x.json" with atomic_write_json(path)."""', (False, False, False)),
], ids=["a msg written", "a queued msg rewritten", "an answer written in a loop", "a loose glob",
        "an exclusion", "an existence check", "a stem glob", "a name in another function",
        "prose"])
def test_the_scans_see_a_write_and_a_loose_read_and_nothing_else(source, caught):
    """The healthy state is zero hits, so each pattern is proven on what it is for and on the
    neighbour it must leave alone."""
    lines = _code_lines(source)
    assert (bool(_msg_writes(lines)), bool(_loose_scans(lines)),
            bool(_inbox_writes(lines))) == caught


@pytest.mark.parametrize(("rel", "reason"), SANCTIONED_WRITERS.items())
def test_every_sanctioned_writer_writes_and_says_what_it_owns(rel, reason):
    """The allow-list is the whole instrument: a stale entry silently unpolices a module, and a
    reasonless one teaches the next author that adding a name is a formality."""
    assert (SRC / rel).is_file(), "a moved or deleted writer: point the entry at the new owner"
    assert len(reason) > 40, "say which invariants it holds"
    assert "msg-" in reason or "answer-" in reason, "name the SHAPE it owns"


def test_the_one_writer_is_seen_writing():
    assert WRITER in SANCTIONED_WRITERS
    assert _used()[WRITER][2], "the scan no longer sees a real write, so it sees none"


#: `via` also says how a record that is no inbox message arrived. Listed one by one, so another
#: has to be looked at: an inbox message belongs in `channels.VIAS`.
_NOT_INBOX_VIAS = {
    "vision-util",   # how an image was described
    "web-settings",  # who asked for a restart
    # what wrote a line of the config change log
    "grant apply", "grant decision", "root command warning",
}


@over(SRC)
def _vias(file: Parsed) -> set[str]:
    """Every literal one file passes as `via=` or writes under a `"via"` key."""
    said = [node.value for node in file.nodes
            if isinstance(node, ast.keyword) and node.arg == "via"]
    said += [value for node in file.nodes if isinstance(node, ast.Dict)
             for key, value in zip(node.keys, node.values, strict=True)
             if isinstance(key, ast.Constant) and key.value == "via"]
    return {value.value for value in said
            if isinstance(value, ast.Constant) and isinstance(value.value, str)}


def test_every_via_the_source_writes_is_a_channel():
    """A `via` is a delivery policy. The writer refuses one it does not know, so a channel missing
    from the closed set is a message lost at the moment it is filed."""
    written = set().union(*_vias().values())
    assert {"report", "web", "pending"} <= written, "the scan no longer sees the writers"
    assert written - channels.VIAS <= _NOT_INBOX_VIAS, sorted(written - channels.VIAS)
