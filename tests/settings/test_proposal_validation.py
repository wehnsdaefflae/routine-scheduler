"""Every WRITER of a proposed setting validates it — not only the recommender."""
import json
from pathlib import Path

import pytest
import yaml

from rsched.library import patterns as pattern_files
from rsched.settings import drafts, patterns, validate

SEED = Path(__file__).resolve().parents[2] / "library-seed"


def pattern_doc(**settings):
    return {"title": "Watcher", "summary": "watches things", "workflow": "watch-and-digest",
            "settings": settings}


#: Values the accept route refuses, one per field the operator actually hit. `budgets`
#: `max_minutes` is the F735 case one seam further on (a budget this repo has never had);
#: `connections: {"fau-mail": ...}` names a util where an OAuth provider belongs — the
#: ewsan-bohrdaten-steward case that cost that routine all nine of its proposed settings.
REFUSED = [
    ({"budgets": {"max_turns": 60, "max_minutes": 900}}, "max_minutes"),
    ({"connections": {"fau-mail": {"scopes": ["read"]}}}, "connections"),
    ({"efforts": {"main": "turbo"}}, "efforts"),
    ({"keep_runs": "lots"}, "keep_runs"),
    ({"no_such_setting": True}, "no_such_setting"),
    # feeld-webui-maintainer's creation draft (2026-11-20): a RELATIVE root the accept's
    # `validate_roots` 400s — and with it every other change the person kept.
    ({"fs_write_roots": ["work"]}, "not an absolute path"),
    ({"fs_read_roots": ["~/notes", "~/.credentials"]}, "credential store"),
    # science-freebie-hunter's creation draft: a plural BUCKET NAME holding bare secret names
    # where a `<class>:<name>` entity id belongs. `RoutinePatch` takes it as "a dict", so it
    # was offered, and the whole-draft accept 400d — leaving the routine on its pattern's
    # default cadence with its schedule, permissions and rules unapplied behind it.
    ({"grants": {"secrets": ["FAU_USER"]}}, "is not an entity id"),
    # gpt2-probe-autoresearch's creation draft: `capabilities.jobs: "all"` — `all` is the `runs`
    # dial's vocabulary, the job layer's is off/on. The operator met
    # "capabilities.jobs must be off or on" when he ACCEPTED the new routine's proposed
    # settings, with nothing naming which of the draft's seven fields was at fault, and the
    # whole-draft accept would have taken the other six with it.
    ({"capabilities": {"actions": ["shell"], "jobs": "all"}}, "must be off or on"),
    ({"capabilities": {"write_util": True}}, "unknown key"),
    ({"capabilities": {"actions": "shell"}}, "must be a list"),
]


def test_a_capabilities_mapping_the_accept_takes_still_files():
    """The closed gap must not cost the real vocabulary: every dial, both lists and an omitted
    block all stay fileable. A judge that refused a working proposal would be worse than the
    gap — the accept is whole-draft, so it would block every other change in the same draft.
    """
    real = {"actions": ["revise_util", "shell", "write_util"], "utils": ["mail"],
            "confirm": "creations", "rule_confirm": "always", "remind_confirm": "always",
            "config_confirm": "always", "runs": "last", "reminders": "local", "jobs": "on"}
    assert validate.problem("capabilities", real) == ""
    assert validate.problem("capabilities", {}) == ""
    assert validate.problem("capabilities", None) == ""
    assert validate.problem("capabilities", {"jobs": "off"}) == ""


def test_the_capabilities_gap_is_closed_in_the_table_not_only_in_prose():
    """R2884's design is that the covered set is read from the CODE that checks. So closing a
    GAP means the field moves between the two tables — a reworded allowlist entry would leave
    the field unchecked while reading as if it were handled, and the ratchet test would pass.
    """
    assert "capabilities" in validate.semantic_checks()
    assert "capabilities" not in validate.NO_SEMANTIC_CHECK


@pytest.mark.parametrize(("settings", "named"), REFUSED)
def test_the_settings_writer_refuses_a_value_the_accept_would_refuse(tmp_path, settings, named):
    """The defect at the writer itself: every one of these was stored without a word and
    refused on the operator's click."""
    home = tmp_path / "routines"
    changes = {k: {"value": v, "reason": "x"} for k, v in settings.items()}
    with pytest.raises(ValueError) as exc:
        drafts.write(home, "alpha", changes=changes, pattern=None, message="check",
                     source="test")
    assert named in str(exc.value), str(exc.value)
    assert drafts.read(home, "alpha") is None      # and nothing was stored


def test_a_draft_stored_with_a_bucket_shaped_grants_row_still_accepts_the_rest(tmp_path):
    """A draft written BEFORE the judge knew this shape must not be a dead end. The reader
    judges every stored row the same way the writer does, so the unacceptable grants row falls
    away on read and the schedule, permissions and rules beside it survive — the routine gets
    the cadence the person chose instead of its pattern's default, with no migration and
    nothing for anyone to hand-edit out.
    """
    home = tmp_path / "routines"
    path = home / drafts.DIR / "alpha.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"created": "now", "source": "creation", "message": "check",
                                "pattern": None, "changes": {
        "grants": {"value": {"secrets": ["FAU_USER"]}, "reason": "the applying identity"},
        "schedule": {"value": {"friendly": {"frequency": "weekly", "time": "18:00",
                                            "weekdays": [1]}}, "reason": "mondays"},
        "permissions": {"value": ["browser-sessions"], "reason": "it signs in"}}}),
                    encoding="utf-8")
    doc = drafts.read(home, "alpha")
    assert doc is not None
    assert "grants" not in doc["changes"]
    assert sorted(doc["changes"]) == ["permissions", "schedule"]


def test_the_refusal_teaches_the_vocabulary_it_wants(tmp_path):
    """A refusal that names no way forward is a defect in this project: the message carries the
    offending key AND what was allowed instead."""
    with pytest.raises(ValueError) as exc:
        drafts.write(tmp_path / "routines", "alpha",
                     changes={"budgets": {"value": {"max_minutes": 900}, "reason": "x"}},
                     pattern=None, message="check", source="test")
    assert "max_minutes" in str(exc.value) and "max_wall_clock_min" in str(exc.value)


@pytest.mark.parametrize(("settings", "named"), REFUSED)
def test_the_pattern_writer_refuses_invalid_vocabulary(tmp_path, settings, named):
    """The creation-time seam: a pattern's settings become a new routine's values and its
    pending changes, so a pattern storable with invalid vocabulary is a proposal defect on
    every routine made from it. `patterns.problems` judged names only."""
    with pytest.raises(ValueError) as exc:
        patterns.create(tmp_path / "library", "watcher", pattern_doc(**settings))
    assert named in str(exc.value), str(exc.value)
    assert patterns.read(tmp_path / "library", "watcher") is None


def test_following_a_pattern_that_carries_invalid_vocabulary_is_refused_at_the_click(
        api_client, make_routine):
    """The "follow this pattern" seam (`web/routines/settings.propose_pattern`): it copied a
    pattern's values into the draft unvalidated, so the refusal arrived on the ACCEPT — the one
    click where it costs the person every other change in the draft. The pattern is written
    straight to the library file here, which is what a pattern stored before `patterns.create`
    validated (or hand-edited since) looks like.
    """
    c, tmp = api_client
    make_routine("alpha")
    lib = pattern_files.home(tmp / "library")
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "watcher.yaml").write_text(yaml.safe_dump({
        "title": "Watcher", "summary": "watches things", "workflow": "watch-and-report",
        "settings": {"connections": {"fau-mail": {"scopes": ["read"]}}, "keep_runs": 12},
    }), encoding="utf-8")
    r = c.post("/api/routines/alpha/settings/follow", json={"pattern": "watcher"})
    assert r.status_code == 422, r.text
    assert "connections" in r.text
    assert c.get("/api/routines/alpha/settings").json()["draft"] is None


def test_every_shipped_pattern_can_still_be_proposed_whole(tmp_path):
    """The over-strictness half, and the reason the writer cannot just judge every field by the
    routine patch model: `triggers` and `finish_line` are not fields of it at all (the accept
    routes them to their own owners), so judging them by it would refuse all 14 shipped
    patterns — a guard that blocks the operator is worse than the defect it closes.
    """
    home = tmp_path / "routines"
    shipped = patterns.list_all(SEED)
    assert len(shipped) == 12
    for p in shipped:
        changes = {k: {"value": v, "reason": "the value this pattern carries"}
                   for k, v in p["settings"].items()}
        drafts.write(home, p["slug"], changes=changes, pattern=p["slug"],
                     message="check", source="test")
        assert drafts.read(home, p["slug"]) is not None, p["slug"]


@pytest.mark.parametrize(("value", "ok"), [
    ([], True),
    ([{"type": "webhook", "cooldown_s": 900}], True),
    ([{"type": "webook"}], False),                               # the typo a person makes
    ([{"type": "webhook", "cooldown_s": "soon"}], False),
    ([{"type": "webhook", "secret": "x"}], False),               # not a trigger's key
    ([{"type": "report"}], False),                               # the removed report trigger
])
def test_a_trigger_list_is_judged_by_its_own_owner_not_the_patch_model(value, ok):
    """`triggers` has no field on `RoutinePatch` — the accept routes it to
    `patch_merge.reconciled_triggers` — so the patch model refuses every list, `[]` included.
    Judged by the trigger vocabulary instead, which is what makes the shipped patterns (every
    one of which carries `triggers: []`) proposable."""
    assert validate.valid("triggers", value) is ok
    if not ok:
        assert "trigger" in validate.problem("triggers", value)


def test_a_draft_written_before_the_check_does_not_break_the_page(tmp_path):
    """`prune` runs on every settings-page load and rewrites what is left. A document stored
    before the writer validated can hold a value the accept refuses: it is DROPPED there rather
    than raised, because a page that 500s cannot even show the person the draft to discard."""
    home = tmp_path / "routines"
    path = home / drafts.DIR / "alpha.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "created": "t", "source": "legacy", "message": "check", "pattern": None, "reason": "",
        "changes": {"keep_runs": {"value": 12, "reason": "x"},
                    "efforts": {"value": {"main": "turbo"}, "reason": "x"}}}),
        encoding="utf-8")
    left = drafts.prune(home, "alpha", {"keep_runs": 30, "efforts": {}}, assigned="")
    assert left is not None and set(left["changes"]) == {"keep_runs"}


def test_a_draft_proposing_a_relative_root_is_refused_with_the_accept_s_own_sentence(tmp_path):
    """The writer refuses with the SAME sentence the accept route's 400 carries — one rule
    (`fsroots.normalize_roots`), not a second copy that could drift from it."""
    from fastapi import HTTPException

    from rsched.settings.config_fields import validate_roots

    home = tmp_path / "routines"
    with pytest.raises(ValueError) as refused:
        drafts.write(home, "feeld-webui-maintainer", pattern=None, message="check",
                     source="creation",
                     changes={"fs_write_roots": {"value": ["work"], "reason": "x"},
                              "keep_runs": {"value": 20, "reason": "y"}})
    with pytest.raises(HTTPException) as accept:
        validate_roots("fs_write_roots", ["work"])
    assert str(refused.value) == accept.value.detail
    assert drafts.read(home, "feeld-webui-maintainer") is None
