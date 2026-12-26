"""Every bundled seed artifact validated against the LIVE contracts it must satisfy."""

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from helpers import tool
from rsched.core.actionkinds import KINDS
from rsched.engine.prompt.capabilities import PERMISSION_NOTE_MAX_CHARS
from rsched.library import docs
from rsched.library.pyworkflow import parse_py
from rsched.permissions.fsroots import guarded_roots
from rsched.scheduling.gates.admit_script import ADMIT
from rsched.utils.headercheck import header_problems

REPO = Path(__file__).resolve().parent.parent.parent
LIBRARY_SEED = REPO / "library-seed"
UTIL_SEEDS = sorted((REPO / "util-seed" / "utils").glob("*/main.py"))

SEED_MD = sorted((REPO / "library-seed").rglob("*.md"))
PATTERN_SEEDS = sorted((LIBRARY_SEED / "patterns").glob("*.yaml"))
PERMISSION_SEEDS = sorted((LIBRARY_SEED / "permissions").glob("*.md"))
#: Every seed document a run or a person reads as instructions.
SEED_TEXTS = sorted([*SEED_MD, *(LIBRARY_SEED / "workflows").glob("*.py"), *PATTERN_SEEDS])


def _ids(paths):
    return [str(p.relative_to(REPO)) for p in paths]


# ---- all seed markdown: phase.json shape + action-kind references ------------------------


@pytest.mark.parametrize("md", SEED_MD, ids=_ids(SEED_MD))
def test_seed_phase_instructions_use_canonical_shape(md):
    """A recipe telling the run to write state/phase.json must show the canonical
    {"phase": ...} shape (or {} to reset) — the state digest's Current-phase line keys
    off it (the LIVE diagram doesn't: the engine tracks stage-module reads instead)."""
    problems = []
    for i, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
        # only whole-file assignments count: `state/phase.json = {...}` (subkey updates and
        # prose that merely mentions the file alongside another dict are not the contract)
        m = re.search(r"phase\.json`?\s*=\s*`?(\{.*)", line)
        if not m:
            continue
        payload = m.group(1)
        if payload.startswith(("{}", '{"phase"', "{phase")):
            continue
        problems.append(f"{md.relative_to(REPO)}:{i}: phase.json payload {payload!r} "
                        'is not the canonical {"phase": ...} shape')
    assert not problems, "\n".join(problems)


def test_seed_prose_names_the_script_the_run_gate_runs():
    """The run gate's custom predicate is `scripts/<ADMIT>.py` — named so because routines
    already ran a `scripts/gate.py` of their own as an IN-RUN check. A recipe told that some
    other file belongs to the run gate writes the predicate where the gate never looks, and
    steers its own check away from a name that was always free."""
    problems = []
    for doc in SEED_TEXTS:
        text = " ".join(doc.read_text(encoding="utf-8").split())   # sentences, not lines
        for sentence in re.split(r"(?<=[.;])\s", text):
            if "run gate" in sentence:
                problems += [f"{doc.relative_to(REPO)}: calls scripts/{name}.py the run gate's "
                             f"(it runs scripts/{ADMIT}.py)"
                             for name in re.findall(r"scripts/(\w+)\.py", sentence)
                             if name != ADMIT]
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("md", SEED_MD, ids=_ids(SEED_MD))
def test_seed_action_references_are_live_kinds(md):
    """Prose of the form 'the `X` action' (or '`X` action') must name a kind the engine
    actually has — a renamed action otherwise lives on in seed prose forever."""
    body = md.read_text(encoding="utf-8")
    problems = [f"{md.relative_to(REPO)}: references unknown action kind `{kind}`"
                for kind in re.findall(r"`(\w+)` action\b", body) if kind not in KINDS]
    assert not problems, "\n".join(problems)


# ---- the shipped patterns, playbooks and permissions ----------------------------------------


WORKFLOW_SEEDS = sorted((LIBRARY_SEED / "workflows").glob("*.py"))


@pytest.mark.parametrize("wf", WORKFLOW_SEEDS, ids=_ids(WORKFLOW_SEEDS))
def test_workflow_seed_parses_and_matches_contract(wf):
    meta = parse_py(wf.read_text(encoding="utf-8"))   # META keys flat, + phases/funcs
    assert meta["slug"] == wf.stem, f"{wf.name}: META slug {meta['slug']!r} ≠ filename"
    unknown = [t for t in (meta.get("tools") or []) if t not in KINDS]
    assert not unknown, f"{wf.name}: tools allowlist names unknown kinds {unknown}"


@pytest.mark.parametrize("pattern", PATTERN_SEEDS, ids=_ids(PATTERN_SEEDS))
def test_seed_pattern_grants_no_credential_store(pattern):
    """Creation writes a pattern's roots straight into the new routine.yaml, past the PATCH
    that refuses a credential store as a folder grant (fsroots.NEVER_GRANTABLE). A seed
    carrying one would mount the console token and the central secrets into every run of
    every routine that follows it."""
    settings = yaml.safe_load(pattern.read_text(encoding="utf-8"))["settings"]
    roots = [*(settings.get("fs_read_roots") or []), *(settings.get("fs_write_roots") or [])]
    assert guarded_roots(roots) == []


PLAYBOOK_SEEDS = sorted((LIBRARY_SEED / "playbooks").glob("*/MAIN.md"))


@pytest.mark.parametrize("pb", PLAYBOOK_SEEDS, ids=_ids(PLAYBOOK_SEEDS))
def test_seed_playbook_setup_names_entities_that_exist(pb):
    """A playbook's optional `setup:` block states what a conversation made from it must be
    GIVEN — its permissions, its held rules, its folder roots — because the brief alone cannot
    say it and a person seeding a conversation otherwise discovers the missing access at reply
    one. The block is prose a person reads and acts on, so a slug in it that names nothing is
    worse than an absent block: it reads as authoritative. Every permission and rule named here
    must be a seed doc that exists, and no root may be a credential store (the hazard
    `fsroots.guarded_roots` refuses on every other path into a routine's config)."""
    meta = yaml.safe_load(pb.read_text(encoding="utf-8").split("---")[1])
    setup = meta.get("setup")
    if setup is None:
        pytest.skip(f"{pb.parent.name} declares no setup block")
    assert isinstance(setup, dict), f"{pb.parent.name}: setup: must be a mapping"
    perms = set(docs.slugs(LIBRARY_SEED / "permissions"))
    rules = set(docs.slugs(LIBRARY_SEED / "rules"))
    unknown = ([f"permission {p!r}" for p in (setup.get("permissions") or []) if p not in perms]
               + [f"rule {r!r}" for r in (setup.get("rules") or []) if r not in rules])
    assert not unknown, f"{pb.parent.name}: setup: names {', '.join(unknown)} — no such seed doc"
    roots = [r for r in (*(setup.get("fs_read_roots") or []),
                         *(setup.get("fs_write_roots") or []),
                         *([setup["workdir"]] if setup.get("workdir") else []))
             if not str(r).startswith("{{")]
    assert guarded_roots(roots) == [], f"{pb.parent.name}: setup: grants a guarded root"


@pytest.mark.parametrize("perm", PERMISSION_SEEDS, ids=_ids(PERMISSION_SEEDS))
def test_seed_permission_note_reaches_the_prompt_whole(perm):
    """A held permission's body is its whole contribution to the prompt, cut on a line
    boundary past PERMISSION_NOTE_MAX_CHARS. The cap is a backstop for library edits; a SEED
    doc past it would lose its last lines of conduct in every run that holds it."""
    body = docs.doc_body(perm.read_text(encoding="utf-8")).strip()
    assert len(body) <= PERMISSION_NOTE_MAX_CHARS


# ---- util-seed: docstring headers pass the engine's own write_util gate ------------------


@pytest.mark.parametrize("util", UTIL_SEEDS, ids=_ids(UTIL_SEEDS))
def test_util_seed_headers_pass_engine_gate(util):
    problems = header_problems(util.read_text(encoding="utf-8"))
    assert problems == [], f"{util.name}: {problems}"


# A seed util ships without passing the selftest gate every written util passes, so its selftest runs
# here: without uv, since a selftest is offline and this interpreter carries every import one reaches, and
# in a process of its own. `doc-read` is the exception: its third-party converters are its subject, so it
# runs as `gu` runs it.
UV_SELFTESTS = frozenset({"doc-read"})


def _selftest_cmd(util: Path) -> list[str]:
    if util.parent.name not in UV_SELFTESTS:
        return [sys.executable, str(util), "--selftest"]
    if uv := tool("uv"):
        return [uv, "run", "--script", str(util), "--selftest"]
    pytest.skip(f"{util.parent.name}'s selftest needs its converter deps, installed by uv — "
                "and uv is not on PATH")


@pytest.mark.parametrize("util", [
    pytest.param(u, id=i, marks=pytest.mark.slow if u.parent.name in UV_SELFTESTS else ())
    for u, i in zip(UTIL_SEEDS, _ids(UTIL_SEEDS), strict=True)])
def test_util_seed_selftest_passes(util, tmp_path):
    done = subprocess.run(_selftest_cmd(util), cwd=tmp_path,
                          capture_output=True, text=True, timeout=300, check=False)
    assert done.returncode == 0, f"{util.parent.name}:\n{done.stdout}\n{done.stderr}"
