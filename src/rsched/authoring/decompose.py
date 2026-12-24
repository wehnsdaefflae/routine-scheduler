"""A workflow pattern applied to one task: the recipe's `main.md` and its stage modules.

The system model writes it in SCOPED calls (the stage outline, then main, then one call per
stage), so no single completion carries the routine and a truncated reply cannot ship a stub.
Every reply is checked, and an unusable one is asked again like a failed call. If any artifact
stays unusable the whole pattern becomes main.md, and the recipe says it is degraded.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from collections.abc import Callable

import frontmatter

from rsched.config import ModelRef, ServerConfig
from rsched.config.outcome import OutcomeConfig
from rsched.core.ids import is_slug
from rsched.endpoints import EndpointRegistry
from rsched.endpoints.subcall import ObservedEndpoint, subcall
from rsched.library import donewhen, taskcontract
from rsched.library.pyworkflow import render_markdown
from rsched.library.workflows import read_workflow
from rsched.lint.workflows import check_problems
from rsched.setup.routine import names_a_measure

from . import decompose_prompts as prompts
from .outcome_contract import done_when_line
from .recipe import Recipe, pattern_source

log = logging.getLogger("rsched.authoring.decompose")

DECOMPOSE_TIMEOUT_S = 300
#: Tries per artifact, over transport errors and unusable replies alike.
DECOMPOSE_ATTEMPTS = 2

# Output tokens per artifact: ceilings, which `_budget` lowers to what the model can return.
OUTLINE_MAX_TOKENS = 8000
MAIN_MAX_TOKENS = 16000
STAGE_MAX_TOKENS = 16000

OUTLINE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["stages"],
    "properties": {"stages": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["name", "scope", "inputs", "outputs"],
        "properties": {
            "name": {"type": "string",
                     "description": "kebab-case stage/state name, specific to this task"},
            "scope": {"type": "string", "description": "what THIS stage alone covers"},
            "inputs": {"type": "string",
                       "description": "what it reads: state/ files, prior stages' outputs"},
            "outputs": {"type": "string",
                        "description": "the exact files/decisions it produces"}}}}},
}

MAIN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["main"],
    "properties": {"main": {"type": "string",
                            "description": "main.md body: the entry state-machine that routes "
                                           "into the stages"}},
}

STAGE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["body"],
    "properties": {"body": {"type": "string",
                            "description": "the stage's complete markdown module"}},
}

#: Picks the endpoint and model to ask, again after every failure.
Resolve = Callable[[], tuple[ObservedEndpoint, ModelRef]]


def decompose(server: ServerConfig, slug: str, instruction: str, *,
              done_when: list[str] | None = None, never: list[str] | None = None,
              outcome: OutcomeConfig | None = None) -> Recipe:
    """The recipe for `instruction` on the library pattern `slug`.

    `done_when` is what the person said a finished run delivers, `never` what it must never do,
    `outcome` what the routine exists to produce; each lands in the recipe, and the degraded
    fallback keeps all three. Raises only when the pattern itself cannot be read.
    """
    meta, raw = read_workflow(server.libraries_home, slug)
    source = pattern_source(server.libraries_home, slug, meta)
    tools = meta.get("tools")
    done_when, never = list(done_when or []), list(never or [])
    checks = [] if check_problems(meta.get("checks"), slug) else meta.get("checks") or []
    try:
        main, stages = generate_recipe(
            EndpointRegistry(server).for_system, raw, instruction, slug=slug,
            pins=_pins(meta, checks), done_when=done_when, never=never, outcome=outcome,
            checks=checks)
    except Exception as exc:
        log.warning("decompose(%s) pipeline failed — materializing the whole pattern as "
                    "main.md", slug, exc_info=exc)
        kept = [*done_when, *([done_when_line(outcome)] if outcome else [])]
        return Recipe(main=render_markdown(raw, meta, done_when=kept, never=never),
                      source=source, tools=tools, degraded=f"{type(exc).__name__}: {exc}")
    return Recipe(main=main, stages=stages, source=source, tools=tools)


def _pins(meta: dict, checks: list[dict]) -> list[str]:
    """The paths the recipe must keep literally: the pattern's declared deliverables
    (`META["pin"]`, one or a list) and those its `CHECKS` read. Given an instruction that itself
    describes a routine, a generator may build THAT routine and drop the pattern's deliverable.
    """
    pin = meta.get("pin") or []
    return list(dict.fromkeys([*([pin] if isinstance(pin, str) else pin),
                               *(check["path"] for check in checks)]))


def generate_recipe(resolve: Resolve, raw: str, instruction: str, *, slug: str,
                    pins: list[str], done_when: list[str], never: list[str],
                    outcome: OutcomeConfig | None = None,
                    checks: list[dict] | None = None) -> tuple[str, dict[str, str]]:
    """`(main, {stage: body})` from the model behind `resolve`; raises when any artifact stays
    unusable or a pinned path was dropped.
    """
    author = _Author(resolve, slug)
    ctx = prompts.context(raw, instruction)
    outline = author.write("outline", prompts.outline_prompt(ctx, pins), OUTLINE_SCHEMA,
                           OUTLINE_MAX_TOKENS, _usable_outline)
    main = author.write(
        "main", prompts.main_prompt(ctx, outline, pins, done_when=done_when, never=never,
                                    outcome=outcome),
        MAIN_SCHEMA, MAIN_MAX_TOKENS,
        lambda data: _usable_main(data, [s["name"] for s in outline], bool(never), outcome))
    stages = {s["name"]: author.write(f"stage {s['name']}",
                                      prompts.stage_prompt(ctx, outline, main, s, pins),
                                      STAGE_SCHEMA, STAGE_MAX_TOKENS, _usable_stage)
              for s in outline}
    if missing := [p for p in pins if not any(p in text for text in (main, *stages.values()))]:
        raise ValueError(f"decompose dropped pinned deliverable(s): {missing}")
    return main, _with_checks(stages, outline, checks or [])


class _Author:
    """The system model, asked for one artifact at a time."""

    def __init__(self, resolve: Resolve, slug: str):
        self._resolve = resolve
        self._slug = slug
        self._endpoint, self._ref = resolve()

    def write[T](self, what: str, prompt: str, schema: dict, max_tokens: int,
                 usable: Callable[[dict], T]) -> T:
        """The artifact `usable` accepts, asked for up to DECOMPOSE_ATTEMPTS times.

        The model is picked again after a failure: one that failed hard is cooling down, so the
        next attempt lands on its fallback instead of the same dead endpoint.
        """
        last: Exception | None = None
        for attempt in range(1, DECOMPOSE_ATTEMPTS + 1):
            try:
                comp = subcall(
                    self._endpoint, self._ref, [{"role": "user", "content": prompt}],
                    schema=schema, max_tokens=_budget(self._ref, max_tokens),
                    timeout=DECOMPOSE_TIMEOUT_S,
                    purpose=f"Decompose {what} → {self._slug}", kind="decompose")
                return usable(comp.parsed if comp.parsed is not None else json.loads(comp.text))
            except Exception as exc:
                last = exc
                log.warning("decompose(%s) %s attempt %d/%d on %s failed: %s", self._slug, what,
                            attempt, DECOMPOSE_ATTEMPTS, self._ref.model, exc)
                with contextlib.suppress(Exception):
                    self._endpoint, self._ref = self._resolve()
        raise last or RuntimeError(f"decompose {what} failed")


def _budget(ref: ModelRef, want: int) -> int:
    """The output tokens one call asks for: `want`, but never more than the model's resolved
    cap, which a provider answers with an error or a truncation. An unresolved cap (0, None)
    leaves `want` standing.
    """
    cap = int(ref.max_tokens or 0)
    return min(want, cap) if cap else want


# -- what makes a reply usable: each returns the artifact or raises, which is asked again --------

def _usable_outline(data: dict) -> list[dict]:
    """The well-formed stages, once per name; the rest are dropped."""
    outline: dict[str, dict] = {}
    for row in data.get("stages") or []:
        stage = {key: str(row.get(key, "")).strip() for key in ("scope", "inputs", "outputs")}
        name = str(row.get("name", ""))
        if is_slug(name) and name not in outline and stage["scope"]:
            outline[name] = {"name": name, **stage}
    if not outline:
        raise ValueError("outline produced no usable stages")
    return list(outline.values())


def _usable_main(data: dict, stages: list[str], needs_never: bool,
                 outcome: OutcomeConfig | None) -> str:
    """main.md's body: it routes to every stage, its `## Done when` has the shape every finish
    is held to, and it carries what the person settled.
    """
    main = str(data.get("main") or "").strip()
    if not main:
        raise ValueError("empty main")
    if missing := [name for name in stages if f"stages/{name}.md" not in main]:
        raise ValueError(f"main.md does not route to stage(s): {missing}")
    lines = donewhen.parse(main)
    if not lines:
        raise ValueError("main.md has no `## Done when` section with a d1 line")
    if found := donewhen.problems(main, set(stages)):
        raise ValueError("; ".join(found))
    _hold_contract(main, [(line["id"], line["text"]) for line in lines])
    if needs_never and not re.search(r"^## Never\s*$", main, re.MULTILINE):
        raise ValueError("main.md has no `## Never` section for what the user prohibited")
    if outcome:
        measures = [m.id for m in outcome.measures]
        if not any(names_a_measure(line["text"], measures) for line in lines):
            raise ValueError("no `## Done when` line names an outcome measure")
    return main


def _usable_stage(data: dict) -> str:
    body = str(data.get("body") or "").strip()
    if len([line for line in body.splitlines() if line.strip()]) < 2:
        raise ValueError("stage came back as a one-line stub")
    _hold_contract(body, [])
    return body


def _hold_contract(text: str, done_when: list[tuple[str, str]]) -> None:
    """Refuse a main or stage that asks its run for bookkeeping (`taskcontract`)."""
    if found := [*taskcontract.done_when_findings(done_when),
                 *taskcontract.ledger_findings(text)]:
        raise ValueError("; ".join(found))


def _with_checks(stages: dict[str, str], outline: list[dict],
                 checks: list[dict]) -> dict[str, str]:
    """`stages` with each of the pattern's exit checks in the `outputs:` frontmatter of the
    stage whose outline names its path among what it produces. A check no stage claims is left
    out, never guessed onto one: a wrong stage would refute a `met` it has nothing to do with.
    """
    out = dict(stages)
    for row in outline:
        declared = [dict(check) for check in checks
                    if check["path"] in str(row.get("outputs") or "")]
        if not declared or row["name"] not in out:
            continue
        post = frontmatter.loads(out[row["name"]].strip())   # keeps any frontmatter it had
        had = post.metadata.get("outputs")
        post.metadata["outputs"] = [*(had if isinstance(had, list) else []), *declared]
        out[row["name"]] = frontmatter.dumps(post, sort_keys=False) + "\n"
    return out
