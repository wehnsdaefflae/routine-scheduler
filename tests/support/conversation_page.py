"""What several browser tests of an open conversation build the same way: a run with a transcript,
the access rows of its config, its settings panel, and a second signed-in page on a phone."""

from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from pathlib import Path

import yaml
from playwright.sync_api import expect

from rsched.core.paths import atomic_write_json
from ui_helpers import TOKEN, start_conversation
from viewports import PHONE

ASK = "Weigh the two options."
ANSWER = "Option B, on the cost curve."
RUN_TS = "20260827-100000"

HEADER = {"type": "header", "run_id": "X", "routine": "X",
          "workflow": {"slug": "converse", "commit": "abc", "version": 3}, "depth": 0}


def finish_event(summary: str = ANSWER, *, turns: int = 1, **payload) -> dict:
    """The finish event that IS a conversation's reply."""
    return {"type": "finish", "turns": turns, "usage_total": {"in": 18, "out": 2},
            "payload": {"status": "ok", "summary": summary, **payload}}


#: Two complete turns and the reply that ended them: what a fork, a rewind or a hand-back stands on.
#: Two, so that the reply's own turn is told from a constant 1.
REPLY_EVENTS = [
    HEADER,
    {"type": "assistant_action", "turn": 1, "usage": {"in": 9, "out": 1},
     "payload": {"kind": "read_file", "say": "orienting", "path": "state/plan.md"}},
    {"type": "observation", "turn": 1, "payload": {"kind": "read_file", "content": "PLAN"}},
    {"type": "assistant_action", "turn": 2, "usage": {"in": 9, "out": 1},
     "payload": {"kind": "write_file", "say": "noting it", "path": "state/notes.md"}},
    {"type": "observation", "turn": 2, "payload": {"kind": "write_file", "ok": True}},
    finish_event(turns=2),
]


def seed_transcript(home: Path, events: list[dict], *, ts: str = RUN_TS, state: str = "finished",
                    turn: int = 1, **status) -> Path:
    """Give the conversation at `home` a run whose transcript is `events`; returns its directory.
    `status` is merged into the run's status.json."""
    run_dir = home / "runs" / ts
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "transcript.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    atomic_write_json(run_dir / "status.json", {"state": state, "turn": turn, **status})
    return run_dir


def with_a_reply(ui, page, *, events: list[dict] | None = None, **run) -> tuple[str, Path]:
    """An open conversation whose one run ended in a reply; returns its slug and directory. `run`
    is passed to `seed_transcript`."""
    slug, home = start_conversation(ui, page, ASK)
    if events is None:
        events, run = REPLY_EVENTS, {"turn": 2, **run}
    seed_transcript(home, events, **run)
    page.reload()
    return slug, home


def reply(page, text: str = ANSWER):
    """The reply bubble that says `text`, once it shows."""
    bubble = page.locator(".msg.assistant", has_text=text)
    expect(bubble).to_be_visible()
    return bubble


def set_status(run_dir: Path, **fields) -> None:
    """Merge `fields` into a run's status.json: its turn count, its goals, that its reply was
    final."""
    path = run_dir / "status.json"
    atomic_write_json(path, {**json.loads(path.read_text(encoding="utf-8")), **fields})


def empty_playbooks(ui) -> Path:
    """The console's library with an EMPTY `playbooks/` directory; returns the library's home. The
    directory itself stays: without it the catalog read fails, which is another case."""
    home = ui.tmp / "library"
    shutil.rmtree(home / "playbooks", ignore_errors=True)
    (home / "playbooks").mkdir()
    return home


def held_grants(home: Path) -> dict:
    """The access decisions on record in the conversation's own config."""
    return yaml.safe_load((home / "routine.yaml").read_text(encoding="utf-8")).get("grants") or {}


def set_grants(home: Path, rows: dict[str, bool]) -> None:
    """Add access decisions to the conversation's own config, as a hand edit: True was allowed
    forever, False declined forever."""
    path = home / "routine.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    cfg["grants"] = {**(cfg.get("grants") or {}), **rows}
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")


def open_settings(page, ready: str) -> None:
    """Unfold the header's settings panel and wait for the card `ready` selects. The panel's OWN
    summary: the cards inside it fold behind summaries of theirs."""
    page.locator(".conv-caps > summary").click()
    page.wait_for_selector(ready)


@contextmanager
def phone_page(ui, browser):
    """A signed-in page of a phone, whose pointer cannot hover."""
    phone = browser.new_context(has_touch=True, is_mobile=True, ignore_https_errors=True,
                                viewport=PHONE)
    try:
        page = phone.new_page()
        page.add_init_script(f"localStorage.setItem('rsched_token', {TOKEN!r})")
        yield page
    finally:
        phone.close()
