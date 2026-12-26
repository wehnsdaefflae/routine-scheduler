"""Every action kind's result reads as a sentence in the transcript, never as its raw payload."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from rsched.core.actionkinds import KINDS

_FIXTURE = """async (payloads) => {
  const {createTranscript} = await import('/static/components/transcript/transcript.js');
  const box = document.createElement('div'); box.id = 'words'; document.body.append(box);
  const t = createTranscript(box, {isLive: () => true});
  payloads.forEach((payload, i) => {
    t.add({type: 'assistant_action', turn: i + 1, ts: '2026-01-01T00:00:00Z',
           payload: {kind: payload.kind, say: 'fixture'}});
    t.add({type: 'observation', turn: i + 1, ts: '2026-01-01T00:00:01Z', payload});
  });
  return [...box.querySelectorAll('.obs-collapse')].map((row) => ({
    line: row.querySelector('summary').textContent, cls: row.className,
    text: row.querySelector('.obs').textContent }));
}"""

#: A result → the summary line it reads as, and the state its row is coloured by.
CASES = [
    ({"kind": "delete", "path": "state/old", "type": "dir", "bytes_freed": 2048, "removed": True},
     "deleted directory state/old (2048 bytes)", ""),
    ({"kind": "delete", "path": "state/x", "error": "no such path"},
     "delete state/x FAILED: no such path", "error"),
    ({"kind": "move", "src": "a.md", "dst": "b.md", "bytes_moved": 1, "moved": True},
     "moved a.md → b.md (1 byte)", ""),
    ({"kind": "mkdir", "path": "state/new", "created": True}, "directory state/new created", ""),
    ({"kind": "mkdir", "path": "state/new", "created": False},
     "directory state/new was already there", ""),
    ({"kind": "goal", "verb": "add", "message": "g1 added.\nGOALS NOW:\ng1 open", "ledger": []},
     "g1 added. …", ""),
    ({"kind": "goal", "verb": "add", "rejected": True, "reason": "no quote"},
     "goal REFUSED: no quote", "refused"),
    ({"kind": "job", "verb": "create", "message": "job 'j' created (active)", "id": "j"},
     "job 'j' created (active)", ""),
    ({"kind": "report", "title": "it broke", "filed": True, "id": "R7", "target": "fixer"},
     'report R7 "it broke" filed for fixer — read at its next scheduled run', ""),
    ({"kind": "report", "title": "it broke", "filed": True, "id": "R8"},
     'report R8 "it broke" filed for triage', ""),
    ({"kind": "report", "target": "fixr", "unknown_target": True, "suggestions": ["fixer"]},
     'report REFUSED: no routine "fixr" (close matches: fixer)', "refused"),
    ({"kind": "report", "target": "fixer", "thread_cap": 3, "open_to_target": ["R1", "R2", "R3"]},
     "report REFUSED: 3 reports to fixer already open (R1, R2, R3), the limit is 3", "refused"),
    ({"kind": "report", "target": "parent", "runtree": True, "delivered": True, "hook": "h1",
      "addressee": "parent"}, "message sent to parent — read at its next turn", ""),
    ({"kind": "read_rule", "name": "be-kind", "content": "# Be kind", "lines": 1, "held": True},
     'rule "be-kind" (1 line), bound here …', ""),
    ({"kind": "read_rule", "name": "nope", "missing": True, "available": ["be-kind"]},
     'rule "nope" does not exist (available: be-kind)', "refused"),
    ({"kind": "write_rule", "name": "be-kind", "written": True, "created": False,
      "holders": ["uir"]}, 'rule "be-kind" revised, committed — binds uir', ""),
    ({"kind": "remove_util", "name": "old", "callers": ["new"]},
     'remove_util "old" REFUSED: still called by new', "refused"),
    ({"kind": "write_util", "name": "u", "edit_failed": True, "reason": "anchor not found"},
     'write_util "u": NOT applied — anchor not found', "error"),
    ({"kind": "schedule_run", "target": "uir", "cancelled": 1, "id": "s1"},
     "1 one-shot of uir cancelled (s1)", ""),
    ({"kind": "create_routine", "slug": "new", "draft": True, "updated": False},
     'draft of routine "new" stored — nothing created yet', ""),
    ({"kind": "manage_lane", "queued": True, "id": "p1", "proposal": "create lane Morning"},
     "create lane Morning queued as a proposal (p1) — nothing changes until you accept it", ""),
    ({"kind": "manage_lane", "verb": "create", "lane": {
        "name": "Morning", "id": "l1", "members": [{"slug": "a"}, {"slug": "b"}]}},
     'lane created: "Morning" (l1): a → b', ""),
    ({"kind": "detach", "taskid": "bg-c-1", "label": "crawl", "workflow": "general-task"},
     'background task "crawl" started as bg-c-1 (general-task) — its result arrives here', ""),
    ({"kind": "list_models", "roles": {"main": {"catalog": "m"}, "uncensored": None},
      "models": [{"name": "m"}]}, "1 model in the catalog …", ""),
    ({"kind": "do_nothing", "reasoning": "the queue is empty"},
     "nothing was done, on purpose: the queue is empty", ""),
    ({"kind": "memory_read", "search": "parser", "runs": 4, "broadened": False,
      "hits": [{"run": "r1", "turn": 2, "snippet": "the parser"}]},
     'past runs searched for "parser": 1 hit in 4 runs …', ""),
    ({"kind": "memory_write", "name": "topic", "error": "the note is sealed"},
     "memory_write topic FAILED: the note is sealed", "error"),
    ({"kind": "script", "name": "render", "missing": True, "available": []},
     'script "render" does not exist (available: none)', "refused"),
    ({"kind": "script", "name": "render", "error": "undeclared call"},
     "script render NOT run: undeclared call", ""),
    ({"kind": "util", "name": "fetch", "engine_error": True, "error": "KeyError: 'x'"},
     "util fetch FAILED: KeyError: 'x'", ""),
    ({"kind": "util", "name": "fetch", "exit": 126, "stdout": "", "stderr": "no",
      "jail_refused": "a write root is gone"},
     "util fetch NOT run — the jail refused it: a write root is gone", "refused"),
    ({"kind": "shell", "exit": 126, "jail_refused": "a write root is gone"},
     "shell NOT run — the jail refused it: a write root is gone", "refused"),
    ({"kind": "edit_file", "path": "a.md", "replacements": 1, "then_script": {
        "kind": "script", "name": "check", "exit": 126, "jail_refused": "no root"}},
     "replaced 1 occurrence(s) in a.md …", "refused"),
    ({"kind": "write_file", "path": "a.md", "rejected": True, "reason": "read it first"},
     "write_file a.md REFUSED: read it first", "refused"),
    ({"kind": "kill", "n": 2, "status": "stopping"},
     "child run #2 was told to stop and is still winding down", ""),
    ({"kind": "wait", "finished": [], "interrupted_by_user": True},
     "wait paused — a user message arrived", ""),
]


def _rows(ui, ui_page, payloads):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    return ui_page.evaluate(_FIXTURE, payloads)


def test_each_result_says_what_happened(ui, ui_page):
    rows = _rows(ui, ui_page, [payload for payload, _, _ in CASES])
    assert [r["line"] for r in rows] == [f"result — {line}"[:len("result — ") + 122]
                                         for _, line, _ in CASES]
    assert [r["cls"].removeprefix("obs-collapse").strip() for r in rows] == [
        f"obs-{state}" if state else "" for _, _, state in CASES]


def test_no_action_kind_falls_back_to_its_payload(ui, ui_page):
    """A new kind needs words here. A finish that stood leaves no observation, and the two search
    kinds are recorded as the util call they are."""
    kinds = [k for k in KINDS if k not in ("finish", "websearch", "code_search")]
    rows = _rows(ui, ui_page, [{"kind": kind} for kind in kinds])
    assert [k for k, r in zip(kinds, rows, strict=True) if '"kind"' in r["text"]] == []


def test_a_path_that_led_elsewhere_and_a_riding_script_the_jail_refused_are_said(ui, ui_page):
    rows = _rows(ui, ui_page, [
        {"kind": "delete", "path": "x.md", "bytes_freed": 3, "resolved_path": "/data/x.md"},
        {"kind": "edit_file", "path": "a.md", "replacements": 1, "then_script": {
            "kind": "script", "name": "check", "exit": 126, "jail_refused": "no root"}}])
    assert "resolved outside the working directory: /data/x.md" in rows[0]["text"]
    assert "then_script check NOT run — the jail refused it: no root" in rows[1]["text"]
    assert "exit 126" not in rows[1]["text"]


@pytest.mark.parametrize("payload", [
    {"kind": "write_file", "path": "x.md", "bytes": 3},
    {"kind": "write_file", "path": "x.md", "error": "read it first"},
    {"kind": "edit_file", "path": "x.md", "replacements": 1},
    {"kind": "read_file", "path": "x.md", "content": "1: a"},
    {"kind": "read_file", "files": [{"path": "x.md", "content": "1: a", "start_line": 1,
                                     "end_line": 1, "total_lines": 1}]}],
    ids=["write", "refused-write", "edit", "read", "read-several"])
def test_a_read_or_write_that_led_elsewhere_says_where(ui, ui_page, payload):
    """The relative path looks right on the row, so the row names the file really touched."""
    [plain, led] = _rows(ui, ui_page, [payload, {**payload, "resolved_path": "/data/x.md"}])
    assert "resolved outside the working directory: /data/x.md" in led["text"]
    assert "resolved outside" not in plain["text"]


def test_a_rule_is_rendered_as_the_prose_it_is(ui, ui_page):
    _rows(ui, ui_page, [{"kind": "read_rule", "name": "r", "held": False, "lines": 1,
                         "content": "Say **why**."}])
    expect(ui_page.locator("#words .obs strong")).to_have_text("why")


@pytest.mark.parametrize(("payload", "said"), [
    ({"kind": "delete", "path": "state/x", "type": "file", "bytes_freed": 3, "removed": True},
     "deleted state/x (3 bytes)"),
    ({"kind": "write_file", "path": "a.md", "bytes": 5}, "wrote 5 bytes to a.md"),
    ({"kind": "edit_file", "path": "a.md", "replacements": 1, "resolved_path": "/data/a.md"},
     "replaced 1 occurrence(s) in a.md\nresolved outside the working directory: /data/a.md"),
    ({"kind": "memory_read", "search": "parser", "runs": 1, "hits": []},
     'past runs searched for "parser": 0 hits in 1 run'),
    ({"kind": "util", "name": "fetch", "exit": 126, "jail_refused": "no root"},
     "util fetch NOT run — the jail refused it: no root")])
def test_a_typed_command_answers_in_the_same_words(ui, ui_page, payload, said):
    ui_page.goto(f"{ui.url}/#/routines")
    ui_page.wait_for_selector("h1")
    assert ui_page.evaluate("""async (p) => {
      const {commandResult} = await import('/static/views/conversations/command-result.js');
      return commandResult(p).textContent; }""", payload) == said
