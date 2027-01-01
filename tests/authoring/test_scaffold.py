"""What a new routine's directory holds when it is scaffolded: a config that loads clean, a recipe of its
own rendered from its pattern, and, when no model could write its stages, the reason."""

import json
import shutil
from pathlib import Path

import frontmatter
import pytest
import yaml

from rsched.authoring.recipe import materialize
from rsched.authoring.scaffold import scaffold
from rsched.config import DEFAULT_RULES, ServerConfig, load_routine
from rsched.library.pyworkflow import parse_py
from rsched.settings import patterns

SEED = Path(__file__).resolve().parents[2] / "library-seed"


@pytest.fixture
def server(tmp_path) -> ServerConfig:
    """An empty routines home beside the shipped library."""
    server = ServerConfig()
    server.routines_home = tmp_path / "routines"
    server.routines_home.mkdir()
    server.libraries_home = SEED
    return server


def _scaffold(server, slug: str, **fields) -> Path:
    return scaffold(server, **{"slug": slug, "name": slug.title(), "instruction": "x",
                               "workflow_slug": "general-task", **fields})


def test_a_new_routine_is_born_holding_decision_card(server):
    """The operator's answer of 2026-12-30: "Add `decision-card` to DEFAULT_RULES, so new
    routines inherit it". The 12-26 split moved question-craft out of `ask-policy` into the new
    rule and the default set quietly lost that half. Three things have to hold together — the
    constant names it, the seed library ships the document (creation DROPS a default the library
    lacks) and the settings pattern carries it (a pattern's rules REPLACE the defaults) — so the
    test is the delivered fact and not any one of them.
    """
    cfg, problems = load_routine(_scaffold(server, "card-holder"))
    assert problems == []
    assert "decision-card" in cfg.rules
    assert "decision-card" in DEFAULT_RULES
    assert (SEED / "rules" / "decision-card.md").is_file()


def test_a_scaffolded_routine_loads_clean_and_follows_its_settings_pattern(server):
    """The pattern's budgets, rules and permissions are written into the routine's own file, so
    reading routine.yaml tells what it can do. A rule is held by slug and never copied, so a
    revision reaches every holder; nothing is installed in the repository's hooks."""
    d = _scaffold(server, "papers-radar", instruction="# Instruction\n\nCollect papers.",
                  cron="0 8 * * 1")
    cfg, problems = load_routine(d)
    assert cfg is not None and problems == [], problems
    assert cfg.cron == "0 8 * * 1" and cfg.workflow_slug == "general-task"
    assert (d / ".git").is_dir()
    assert not (d / ".git" / "hooks" / "post-commit").exists()
    assert (d / ".gitignore").read_text().startswith("runs/")
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    pattern = patterns.read(SEED, raw["pattern"])
    assert pattern is not None
    assert raw["budgets"]["max_turns"] == pattern["settings"]["budgets"]["max_turns"]
    assert set(raw["rules"]) == set(pattern["settings"]["rules"])
    assert set(cfg.rules) >= {"web-research", "decision-record"}
    assert not (d / "rules").exists()
    assert set(raw["permissions"]) == set(cfg.permissions)
    assert "util-authoring" in cfg.permissions
    assert "self-modification" not in cfg.permissions


def test_a_scaffolded_recipe_is_its_own_main_md_with_a_done_when(server):
    """No library is needed at run time. The prompt names held rules itself, so the recipe
    carries none of their prose."""
    main = (_scaffold(server, "papers-radar") / "main.md").read_text()
    assert "## Done when" in main
    assert "## Standing practices" not in main and "improve-" not in main


@pytest.mark.parametrize("slug", ["papers-radar", "Bad Slug"], ids=["taken", "not-a-slug"])
def test_a_slug_that_is_taken_or_is_none_is_refused(server, slug):
    _scaffold(server, "papers-radar")
    with pytest.raises(ValueError):
        _scaffold(server, slug)


def test_scaffold_writes_and_loads_tags(server):
    d = _scaffold(server, "tagged", tags=["meta", "custom"])
    cfg, problems = load_routine(d)
    assert problems == [] and cfg.tags == ["meta", "custom"]
    assert yaml.safe_load((d / "routine.yaml").read_text())["tags"] == ["meta", "custom"]


def test_scaffold_writes_home_as_tilde_and_a_root_beside_it_verbatim(server, tmp_path, monkeypatch):
    """`~` stands for $HOME and nothing else: a sibling directory whose name merely starts with the
    same characters would be written as a path that names no directory at all."""
    home = tmp_path / "me"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    d = _scaffold(server, "rooted",
                  fs_read_roots=[str(tmp_path / "me-data"), str(home / "notes")])
    raw = yaml.safe_load((d / "routine.yaml").read_text())
    assert raw["fs_read_roots"] == [str(tmp_path / "me-data"), "~/notes"]


def test_a_degraded_build_names_its_cause_in_the_ledger_and_as_a_health_event(server):
    """No endpoint is configured, so no stage could be generated. The routine still runs, and an
    audit that cannot read the daemon's journal finds the reason in both places."""
    d = _scaffold(server, "born-degraded")
    ledger = (d / "LEDGER.md").read_text(encoding="utf-8")
    assert "scaffolded without generated stages" in ledger
    assert "fully functional" in ledger
    assert "Cause: " in ledger
    stream = server.routines_home / ".control" / "health-events.jsonl"
    event = json.loads(stream.read_text(encoding="utf-8").splitlines()[-1])
    assert event["event"] == "wizard_build_degraded"
    assert event["routine"] == "born-degraded" and event["detail"]


RECORDER = ('"""Records what it finds and nothing else."""\n'
            "from routine.actions import read_file, write_file\n"
            'META = {"name": "Recorder", "slug": "recorder", "description": "records",\n'
            '        "when_to_use": "w", "version": 1, "tags": ["a", "b", "c"],\n'
            '        "tools": ["read_file", "write_file"]}\n'
            'PHASES = ["steady"]\n'
            'DONE_WHEN = ["d1 · record — the finding is recorded"]\n'
            "def main():\n    record()\n"
            'def record():\n    """Record the finding."""\n')


def test_a_patterns_tools_allowlist_is_stamped_into_main_md(server, tmp_path):
    """The engine reads the allowlist from main.md's frontmatter; a pattern that names none leaves
    the routine unrestricted."""
    library = tmp_path / "library"
    shutil.copytree(SEED, library, ignore=shutil.ignore_patterns("__pycache__"))
    (library / "workflows" / "recorder.py").write_text(RECORDER, encoding="utf-8")
    server.libraries_home = library
    narrowed = _scaffold(server, "recorder", workflow_slug="recorder")
    assert frontmatter.load(narrowed / "main.md").metadata["tools"] == ["read_file", "write_file"]
    assert "tools" not in frontmatter.load(_scaffold(server, "wide") / "main.md").metadata


def test_materialize_carries_the_pattern_and_where_it_came_from():
    """The baseline no model wrote: the pattern verbatim in a fence, under the sections a recipe needs.
    What DONE means is no heading of its own there."""
    source = (SEED / "workflows" / "general-task.py").read_text()
    meta, body = frontmatter.parse(materialize(SEED, "general-task"))
    came_from = meta["materialized_from"]
    assert came_from["slug"] == "general-task"
    assert came_from["version"] == parse_py(source)["version"]
    assert meta["name"] == "General task"
    assert "## Run flow" in body and "## Phases" in body
    assert "```python" in body and "def main():" in body
    assert "## Completion criteria" not in body
    assert "## Standing practices" not in body and "# trait:" not in body


def test_materializing_an_unknown_pattern_raises(tmp_path):
    (tmp_path / "workflows").mkdir()
    with pytest.raises(FileNotFoundError):
        materialize(tmp_path, "no-such-flow")
