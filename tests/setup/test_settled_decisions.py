"""A decision the user has recorded is settled: the surface states it and offers nothing, the library
watch files no question over it, and one it does ask again says what changed since."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from helpers import util_src
from library_world import break_sig, build_world, library_git
from rsched.daemon.watches.library import LibraryWatch
from rsched.library import drift
from rsched.messages import pending
from rsched.setup.remedies import surface_lines
from rsched.setup.surface import BOOT_SEVERITIES, NOTE
from surface_builders import SurfaceRig, row_by_id


class World:
    """A library in git, the watch over it, and the one routine that holds its `sig` util."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.server, self.lib, self.routines = build_world(tmp_path, monkeypatch)
        self._store: Callable[[dict], None] = lambda values: monkeypatch.setattr(
            "rsched.secrets.store.load_secrets", lambda *_a, **_k: values)
        self.watch = LibraryWatch(self.server)
        self.watch.check()                       # the library as it was before any change

    def holder(self, *utils: str, grants: dict | None = None) -> None:
        (self.routines / "holder" / "routine.yaml").write_text(yaml.safe_dump(
            {"description": "t", "permissions": [], "rules": [],
             "capabilities": {"utils": list(utils)}, "grants": grants or {}}), encoding="utf-8")

    def decline_the_pin(self) -> None:
        self._store({"NEW_PIN": "1234"})
        self.holder("sig", grants={"secret:NEW_PIN": False})

    def commit(self, path: str, text: str) -> None:
        (self.lib / path).parent.mkdir(parents=True, exist_ok=True)
        (self.lib / path).write_text(text, encoding="utf-8")
        library_git(self.lib, "add", "-A")
        library_git(self.lib, "commit", "-qm", f"add {path}")

    def questions(self) -> list[dict]:
        return pending.load_all(self.routines)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


RULE = "---\ntags: [x, y, z]\n---\n# rule: x — y\n"


def test_a_declined_secret_is_stated_and_nothing_offers_to_undo_it(tmp_path, monkeypatch):
    """The row still says what the decision costs. It stays out of the boot note, which is for gaps
    a run would otherwise find the hard way."""
    rig = SurfaceRig(tmp_path, monkeypatch)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", lambda: {"EDU_PASSWORD": "x"})
    rig.util("edu-mail", secrets="EDU_PASSWORD")
    surface = rig.read(capabilities={"utils": ["edu-mail"]},
                       grants={"secret:EDU_PASSWORD": False})
    row = row_by_id(surface, "secret:EDU_PASSWORD")
    assert (row["state"], row["severity"], row["fix"]) == ("denied", NOTE, {})
    assert "declined" in row["effect"] and "WITHOUT it" in row["effect"]
    assert surface["verdict"]["blocks"] == 0 and surface["verdict"]["ready"] is True
    assert surface_lines(surface, BOOT_SEVERITIES) == []


def test_a_declined_secret_is_never_asked_about_however_the_library_moves(world):
    """Each commit judges every routine's whole surface again, so a denial read as a gap would
    queue the same decision each time."""
    break_sig(world.lib)
    world.decline_the_pin()
    world.watch.check()
    assert world.questions() == []
    for name in ("one", "two"):
        world.commit(f"rules/{name}.md", RULE)
        world.watch.check()
    assert world.questions() == [] and drift.load(world.routines) == {}


def test_a_question_already_queued_is_withdrawn_once_it_is_decided(world):
    """At the next daemon's first check, since no commit is needed to make a decision settled."""
    break_sig(world.lib)
    world.watch.check()
    assert [q["fields"]["entity"] for q in world.questions()] == ["holder:secret:NEW_PIN"]
    world.decline_the_pin()
    LibraryWatch(world.server).check()
    assert world.questions() == []


def test_a_question_names_the_commit_that_caused_it_and_not_the_newest(world):
    break_sig(world.lib)
    world.commit("rules/innocent.md", RULE)
    world.watch.check()
    (question,) = world.questions()
    trigger = question["fields"]["trigger"]
    assert "which changed the sig util" in trigger
    assert "innocent" not in trigger and "innocent" not in question["summary"]


def test_a_question_asked_again_says_what_changed_since_the_answer(world):
    """A wider claim on the same secret is a new question. Without the reason, being right to ask
    again looks just like forgetting the answer."""
    break_sig(world.lib)
    world.watch.check()
    (first,) = world.questions()
    assert not first["fields"].get("reask")
    drift.settle(world.routines, first, "drift acknowledged")
    pending.drop(world.routines, str(first["id"]))
    world.holder("sig", "sig2")
    world.commit("utils/sig2/main.py", util_src("sig2", secrets="NEW_PIN"))
    world.watch.check()
    (again,) = world.questions()
    reason = again["fields"].get("reask", "")
    assert "needed by sig" in reason and "needed by sig, sig2" in reason
    assert reason in again["summary"]


@pytest.mark.parametrize(("routine", "gap", "says"), [
    ("holder", {"why": "needed by sig, sig2"}, ["needed by sig", "needed by sig, sig2"]),
    ("holder", {"state": "denied"}, ["absent", "denied"]),
    # the answer covers this very gap, so it is never asked
    ("holder", {}, []),
    ("other", {"why": "needed by sig, sig2"}, []),
    ("holder", {"id": "secret:OTHER", "why": "w"}, []),
], ids=["wider", "state", "same", "another routine", "another entity"])
def test_only_an_answer_about_this_very_gap_explains_asking_again(routine, gap, says):
    node = {"id": "secret:NEW_PIN", "state": "absent", "why": "needed by sig"}
    answered = {drift.fingerprint("holder", node): {
        "routine": "holder", "entity": "secret:NEW_PIN", "at": "2026-10-01T00:00:00Z"}}
    reason = drift.reask_reason(answered, routine, node | gap)
    assert bool(reason) is bool(says) and all(part in reason for part in says)
