"""routine.yaml as the loader reads it: an omitted setting takes its declared default, and an unusable
value is reported and defaulted key by key, so one mistake never discards a routine.
"""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
import yaml

from rsched.config import (
    DEFAULT_BUDGETS,
    DEFAULT_CAPABILITIES,
    DEFAULT_DELIBERATION,
    DEFAULT_PERMISSIONS,
    DEFAULT_RULES,
    load_routine,
)
from rsched.config.base import DEFAULT_LADDER, DEFAULT_ROOT_CHECK
from rsched.config.routine import RUNTIME_FIELDS, TOP_KEYS, RoutineConfig
from rsched.config.timezone import server_tz


def _mk_routine(tmp_path, data: dict, slug="testr", files=True) -> Path:
    d = tmp_path / slug
    d.mkdir()
    (d / "routine.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    if files:
        (d / "main.md").write_text("## Run flow\n", encoding="utf-8")
        (d / "instruction.md").write_text("do it", encoding="utf-8")
    return d


def test_routine_full_shape_loads(tmp_path):
    d = _mk_routine(tmp_path, {
        "slug": "testr", "name": "Test", "description": "A test routine.",
        "enabled": True, "tags": ["meta", " demo "],
        "schedule": {"cron": "0 7 * * 1", "tz": "Europe/Berlin"},
        "workflow": {"library_slug": "test-flow", "library_commit": "abc123"},
        "models": {"main": "gpt"},
        "budgets": {"max_turns": 10},
        "permissions": ["util-authoring"],
        "fs_read_roots": ["~/data"],
        "retention": {"keep_runs": 5},
    })
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.slug == "testr" and cfg.name == "Test" and cfg.tags == ["meta", "demo"]
    assert (cfg.cron, cfg.tz) == ("0 7 * * 1", "Europe/Berlin")
    assert (cfg.workflow_slug, cfg.workflow_commit) == ("test-flow", "abc123")
    assert cfg.models["main"] == "gpt"      # role → catalog model NAME
    assert cfg.budgets == {**DEFAULT_BUDGETS, "max_turns": 10}  # merged over defaults
    assert cfg.permissions == ["util-authoring"] and cfg.keep_runs == 5
    assert cfg.fs_read_roots[0].name == "data" and cfg.fs_read_roots[0].is_absolute()


def test_every_omitted_setting_resolves_to_its_declared_default(tmp_path):
    """A routine.yaml saying only what it is about loads with exactly the defaults
    `rsched.api.CONFIG_CONSTANTS` publishes, which is what lets a script read a silent file."""
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "Minimal."}))
    assert problems == []
    assert cfg.slug == "testr" and cfg.name == "testr" and cfg.enabled is True
    assert cfg.budgets == DEFAULT_BUDGETS and cfg.permissions == DEFAULT_PERMISSIONS
    assert "util-authoring" in cfg.permissions        # write_util grant is in the default set
    assert (cfg.rules, cfg.capabilities) == (DEFAULT_RULES, DEFAULT_CAPABILITIES)
    assert (cfg.ladder, cfg.root_check) == (DEFAULT_LADDER, DEFAULT_ROOT_CHECK)
    assert (cfg.deliberation, cfg.models, cfg.efforts) == (DEFAULT_DELIBERATION, {}, {})
    assert cfg.keep_runs == 30


def test_default_ask_timeout_is_deployment_norm(tmp_path):
    """A blocking ask waits a working day by default: a short default is a timeout trap seeded
    into every new routine, so the number is held here."""
    assert DEFAULT_BUDGETS["ask_timeout_min"] == 480
    d = _mk_routine(tmp_path, {"description": "Inherits the default."})
    cfg, problems = load_routine(d)
    assert problems == [] and cfg.budgets["ask_timeout_min"] == 480


def test_the_runtime_fields_are_real_fields_and_never_keys():
    assert set(RoutineConfig.model_fields) >= RUNTIME_FIELDS
    assert not RUNTIME_FIELDS & TOP_KEYS


def test_a_runtime_field_in_routine_yaml_is_reported_and_ignored(tmp_path):
    """The routine's own dir and its tuning are filled by the loader: one found in the file is
    unknown there and the loader's value wins."""
    root = _mk_routine(tmp_path, {"description": "x", "deliberation": "terse",
                                  "dir": "/elsewhere"})
    cfg, problems = load_routine(root)
    assert cfg is not None
    assert cfg.dir == root and cfg.deliberation != "terse"
    assert [p for p in problems if "the loader fills it" in p] == [
        f"{key}: unknown routine.yaml key — the loader fills it, never this file (ignored)"
        for key in ("deliberation", "dir")]


@pytest.mark.parametrize(("raw", "said"), [
    ({"schedule": {"cron": "0 7 * * 1", "disabled": True}}, "`enabled: false`"),
    ({"schedule": {"cron": "0 7 * * 1", "catchup": True}}, "a missed fire is skipped"),
    ({"models": {"subroutine": "m"}}, "children run the routine's MAIN model"),
    ({"deliberation": "terse"}, "belongs in tuning.yaml"),
    ({"budget": {"max_turns": 5}}, "budget: unknown routine.yaml key"),
])
def test_a_retired_spelling_is_refused_and_told_what_replaced_it(tmp_path, raw, said):
    """No old spelling is read under its old meaning: the line names what to write instead, and
    the routine loads as if the key were absent."""
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "x", **raw}))
    assert [p for p in problems if said in p], problems
    assert (cfg.enabled, cfg.models, cfg.budgets) == (True, {}, DEFAULT_BUDGETS)
    assert cfg.deliberation == DEFAULT_DELIBERATION


def test_routine_bad_values_reported_and_defaulted(tmp_path):
    d = _mk_routine(tmp_path, {
        "description": "Bad bits.",
        "schedule": {"cron": "not a cron"},
        "budgets": {"max_turns": "many", "max_lightyears": 3},
        # main is a dict (invalid: model roles are catalog NAMES → per-key drop); sidekick is
        # a valid string but an unknown role kind (deleted with a problem line).
        "models": {"main": {"endpoint": "e"}, "sidekick": "x"},
    })
    cfg, problems = load_routine(d)
    text = " | ".join(problems)
    assert "schedule.cron" in text
    assert "budgets.max_turns" in text and "budgets.max_lightyears: unknown budget" in text
    assert "models.main" in text and "models.sidekick: unknown model kind" in text
    assert cfg.cron == ""                                          # invalid → defaults
    assert cfg.budgets == DEFAULT_BUDGETS and cfg.models == {}
    # none of these problems is fatal to runtime (its gate greps for "missing")
    assert not any("missing" in p for p in problems)


def test_routine_accepts_uncensored_model_role(tmp_path):
    d = _mk_routine(tmp_path, {
        "description": "Has an uncensored referral target.",
        "models": {"tool_call": "normal", "uncensored": "abliterated"},
    })
    cfg, problems = load_routine(d)
    assert not any("uncensored" in p for p in problems)
    assert cfg.models["uncensored"] == "abliterated"


def test_routine_decision_roles_load_beside_the_chat_roles(tmp_path):
    """A decision model is named beside the chat models and kept apart from them; a role nobody
    defines is dropped with the whole vocabulary in its line."""
    d = _mk_routine(tmp_path, {"description": "d", "models": {
        "main": "m", "decision": "jev", "decision_media": "vl8b", "oracle": "x"}})
    cfg, problems = load_routine(d)
    assert cfg.models == {"main": "m", "decision": "jev", "decision_media": "vl8b"}
    assert [p for p in problems if "models." in p] == [
        ("models.oracle: unknown model kind (expected one of ('main', 'tool_call', 'uncensored', "
         "'supervisor', 'decision', 'decision_media'))")]


def test_a_connection_is_kept_by_provider_and_an_unknown_one_dropped(tmp_path):
    """`connections:` names an account per provider; a provider the instance cannot speak to is
    reported and dropped, and the others stand."""
    d = _mk_routine(tmp_path, {"description": "x", "connections": {"bogus": "x", "notion": "ok"}})
    cfg, problems = load_routine(d)
    assert cfg.connections == {"notion": "ok"}
    assert [p.split(":")[0] for p in problems] == ["connections.bogus"]


def test_a_bare_off_in_a_routine_is_the_word_off(tmp_path):
    """The routine keys whose vocabulary has `off`: read as false and dropped, the root check
    would go back to `remote` and the referral to the instance default."""
    d = _mk_routine(tmp_path, {})
    (d / "routine.yaml").write_text("slug: testr\ndescription: d\nroot_check: off\n"
                                    "models: {main: m, uncensored: off}\n", encoding="utf-8")
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.root_check == "off"
    assert cfg.models == {"main": "m", "uncensored": "off"}


@pytest.mark.parametrize(("written", "loaded"), [({}, "landlock"), ({"isolation": "vm"}, "vm"),
                                                 ({"isolation": "landlock"}, "landlock")])
def test_a_routine_says_where_its_commands_run(tmp_path, written, loaded):
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "d", **written}))
    assert (cfg.isolation, problems) == (loaded, [])


@pytest.mark.parametrize("written", ["VM", "vmm", "", None, False, ["vm"]])
def test_an_isolation_that_cannot_be_read_fails_the_load(tmp_path, written):
    """Read as the default it would run in the weaker jail, and only a problem line would say so."""
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "d", "isolation": written}))
    assert cfg is None
    assert [p for p in problems if p.startswith("isolation: ") and "landlock, vm" in p]


def test_the_instances_jail_mode_is_no_routine_key(tmp_path):
    """How hard the jail is insisted on is the instance's: a routine naming the key is told so
    and changes nothing; its own choice is `isolation`."""
    d = _mk_routine(tmp_path, {"slug": "testr", "description": "d", "sandbox": "off"})
    cfg, problems = load_routine(d)
    assert cfg is not None
    assert [line.split(":")[0] for line in problems] == ["sandbox"]


def test_routine_structural_problems(tmp_path):
    d = _mk_routine(tmp_path, {"slug": "Wrong_Name", "description": "x"}, files=False)
    cfg, problems = load_routine(d)
    text = " | ".join(problems)
    assert "not kebab-case" in text and "does not match directory name" in text
    assert "no main.md" in text   # instruction.md is a seed the wizard consumes
    assert cfg is not None  # best-effort config still comes back

    cfg2, problems2 = load_routine(tmp_path)  # no routine.yaml at all
    assert cfg2 is None and len(problems2) == 1


def test_a_schedule_without_a_zone_is_in_the_servers_zone(tmp_path, monkeypatch):
    """The console's schedule editor speaks the SERVER's zone and every friendly save writes it
    beside the cron, so a routine.yaml that names no zone must mean that zone too — not a fixed
    one, which fired a hand-written routine at another place's times on any other host."""
    monkeypatch.setenv("TZ", "America/New_York")
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "x",
                                                         "schedule": {"cron": "0 7 * * *"}}))
    assert problems == [] and cfg.tz == "America/New_York"


def test_a_host_zone_zoneinfo_cannot_load_is_never_the_default(tmp_path, monkeypatch):
    """A default is never a zone the scheduler would choke on: a TZ that is not an IANA key is
    skipped like every other source server_tz cannot load, so the default is the next source's
    zone (UTC when none names one) — never the unloadable string."""
    monkeypatch.setenv("TZ", "Not/A_Zone")
    cfg, problems = load_routine(_mk_routine(tmp_path, {"description": "x"}))
    assert problems == [] and cfg.tz != "Not/A_Zone"
    assert cfg.tz == server_tz() and ZoneInfo(cfg.tz)


def test_retention_keeps_at_least_one_run(tmp_path):
    """Retention deletes `runs[keep_runs:]` after every run, so a hand-edited zero would delete
    the one that just ended and a negative value prunes from the wrong end: the loader refuses
    both, as the routine page does."""
    for bad in (0, -3):
        d = _mk_routine(tmp_path, {"description": "x", "retention": {"keep_runs": bad}},
                        slug=f"keep{abs(bad)}")
        cfg, problems = load_routine(d)
        assert cfg.keep_runs == 30
        assert any(p.startswith("retention.keep_runs:") for p in problems)


def test_a_rejected_gate_reads_like_every_other_problem_line(tmp_path):
    """`where: what`, one line per problem, because the routine page and `rsched validate` print
    the lines as they come; pydantic's own dump spans lines and links its documentation."""
    d = _mk_routine(tmp_path, {"description": "x", "run_gate": {
        "enabled": True, "timeout_s": 999, "checks": [{"kind": "nope"}]}})
    cfg, problems = load_routine(d)
    assert cfg is None
    assert "run_gate.timeout_s: Input should be less than or equal to 300" in problems
    assert any(p.startswith("run_gate.checks[0]: unknown kind 'nope'") for p in problems)
    assert not any("\n" in p or "errors.pydantic.dev" in p for p in problems)


def test_one_bad_list_item_is_dropped_and_the_rest_of_the_routine_stands(tmp_path):
    """A bad list ITEM costs that item and nothing else. Falling back to the defaults for it
    would hand a deliberately locked-down routine the default permissions and capabilities."""
    d = _mk_routine(tmp_path, {"description": "a careful routine", "permissions": [],
                               "capabilities": {}, "schedule": {"cron": "0 7 * * *"},
                               "fs_read_roots": [123, "/srv/ok"]})
    cfg, problems = load_routine(d)
    assert any(p.startswith("fs_read_roots.0:") for p in problems)
    assert cfg.fs_read_roots == [Path("/srv/ok")]
    assert (cfg.description, cfg.cron, cfg.permissions) == ("a careful routine", "0 7 * * *", [])
    assert "write_util" not in cfg.capabilities.get("actions", [])
    assert not any("description is empty" in p for p in problems)


def test_a_path_naming_no_account_is_a_problem_line_not_a_crash(tmp_path):
    """`~bob/x` for an account that does not exist makes pathlib raise RuntimeError, which
    pydantic does not turn into a validation error, so the loader has to: it promises a problem
    line per bad key."""
    d = _mk_routine(tmp_path, {"description": "x",
                               "fs_read_roots": ["~nosuchuser-rsched/data", "/srv/ok"]})
    cfg, problems = load_routine(d)
    assert any(p.startswith("fs_read_roots.0:") and "nosuchuser-rsched" in p for p in problems)
    assert cfg.fs_read_roots == [Path("/srv/ok")]


def test_routine_empty_description_flagged(tmp_path):
    d = _mk_routine(tmp_path, {"schedule": {"cron": "0 7 * * 1"}})
    cfg, problems = load_routine(d)
    assert any("description is empty" in p for p in problems)
    assert cfg.cron == "0 7 * * 1"


def test_routine_explicit_empty_permissions_wins(tmp_path):
    d = _mk_routine(tmp_path, {"description": "x", "permissions": []})
    cfg, problems = load_routine(d)
    assert cfg.permissions == [] and problems == []


def test_routine_null_roots_and_models_get_their_own_defaults(tmp_path):
    """A bare key (YAML null) reads as the FIELD'S OWN empty default, a list for a list field and
    a mapping for a mapping."""
    d = _mk_routine(tmp_path, {"description": "Nulls.", "fs_read_roots": None,
                               "fs_write_roots": None, "models": None, "connections": None})
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.fs_read_roots == [] and cfg.fs_write_roots == [] and cfg.models == {}
    assert cfg.connections == {}


def test_the_escalation_ladder_ships_off_and_is_the_users_to_switch_on(tmp_path):
    """The ladder's switch is in routine.yaml rather than tuning because authority over being
    supervised is not machine-tunable, so a routine that says nothing is OFF."""
    d = _mk_routine(tmp_path, {"slug": "ladder-off", "description": "Inherits the default."},
                    slug="ladder-off")
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.ladder == {"enabled": False, "rung_height": 3}

    d = _mk_routine(tmp_path, {"slug": "ladder-on", "description": "Opted in.",
                               "ladder": {"enabled": True, "rung_height": 2}},
                    slug="ladder-on")
    cfg, problems = load_routine(d)
    assert problems == []
    assert cfg.ladder == {"enabled": True, "rung_height": 2}


def test_a_half_written_ladder_block_keeps_the_other_default(tmp_path):
    d = _mk_routine(tmp_path, {"slug": "ladder-half", "description": "Half.",
                               "ladder": {"enabled": True}}, slug="ladder-half")
    cfg, problems = load_routine(d)
    assert problems == [] and cfg.ladder == {"enabled": True, "rung_height": 3}


@pytest.mark.parametrize(("slug", "block", "needle"), [
    ("lad-a", {"enabled": "yes"}, "ladder.enabled"),
    ("lad-b", {"rung_height": 0}, "ladder.rung_height"),
    ("lad-c", {"rung_height": "three"}, "ladder.rung_height"),
    ("lad-d", {"mystery": 1}, "unknown ladder key"),
])
def test_a_bad_ladder_knob_is_reported_and_leaves_the_ladder_off(tmp_path, slug, block, needle):
    """Every degradation here runs toward OFF: the only dangerous value of this field is
    `true`, so a value nobody can read must never be guessed as one."""
    d = _mk_routine(tmp_path, {"slug": slug, "description": "Bad knob.", "ladder": block},
                    slug=slug)
    cfg, problems = load_routine(d)
    assert any(needle in p for p in problems), problems
    assert cfg.ladder == DEFAULT_LADDER


def test_a_bare_ladder_key_reads_as_the_defaults(tmp_path):
    d = _mk_routine(tmp_path, {"slug": "ladder-bare", "description": "Bare.", "ladder": None},
                    slug="ladder-bare")
    cfg, _ = load_routine(d)
    assert cfg.ladder == {"enabled": False, "rung_height": 3}
