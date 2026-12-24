"""STAGE EXIT CHECKS — deterministic sensors a `met` claim meets before the LLM verifier.

A Done-when line names the stage that produces it (`- d2 · publish — the page is published`),
and until now the only judge of `met` was a model reading a transcript tail
(engine/finish/verifier.py), fail-open by design. Where the outcome is a FILE, the proof is
mechanical: either the page was written this run or it was not. So a stage module may DECLARE its
outputs in frontmatter, and those declarations are checked without a model call:

    ---
    outputs:
      - path: state/signal.json
        check: written_this_run
      - path: state/signal.json
        check: state
        key: generated
        equals: today
        binding: true
      - check: script
        name: check_publish
    ---

    # Step: publish — …

THE ONE RULE, inherited from the run gate's checks (gates/checks.py): a check may refute a claim
only when it KNOWS the output is missing. A declaration it cannot read, a script that will not
run, a path it cannot resolve — none of those refute anything; they are recorded as unknown and
the claim goes to the judge as before. A wrong objection costs the run a turn and teaches it to
dismiss the gate; a missed one costs nothing that the verifier was catching anyway.

`binding` is the one thing a sensor has that the judge does not: the judge keeps the last word
(a re-asserted `met` stands as `disputed`), because it reads a tail and can be wrong about work
it cannot see. A binding check read the filesystem, so a re-asserted `met` over a still-failing
binding check is recorded `unmet (check failed)` instead.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from rsched.execution import scripts
from rsched.library.library_docs import parse_lenient
from rsched.runs import finishline
from rsched.runs.fileactivity import file_activity
from rsched.sandbox import sandbox

if TYPE_CHECKING:
    from rsched.engine.loop.run_context import RunContext

# Every import here is at module scope and must stay there (F658, the same rule finishgate.py
# states and `tests/test_finish_stands.py` pins): this module runs ON the finish path, and a
# lazy import resolves FRESH FROM DISK — so a run that edits `src/rsched/` would reach its
# finish with an old caller calling a new module and lose its authored summary. Neither
# `library_docs`, `fileactivity`, `scripts` nor `sandbox` imports the engine back; measured in
# both orders when this module was written.

log = logging.getLogger(__name__)

#: The check kinds this layer answers. Anything else is a declaration it cannot read.
KINDS = ("written_this_run", "state", "script")

#: How long a declared check script may take. A sensor that outlives the finish is not a sensor.
SCRIPT_TIMEOUT_S = 60


def declared(routine_dir: Path, stage: str) -> list[dict]:
    """The `outputs:` a stage module declares, as a list of check dicts — `[]` when the stage
    declares none, has no module, or carries frontmatter that does not parse.

    Read with the library's lenient parser (`library_docs.parse_lenient`), so a hand-edited
    stage module with broken YAML costs a run nothing.
    """
    if not stage:
        return []
    module = Path(routine_dir) / "stages" / f"{stage}.md"
    try:
        text = module.read_text(encoding="utf-8")
    except OSError:
        return []
    meta, _body = parse_lenient(text)
    raw = meta.get("outputs") if isinstance(meta, dict) else None
    return [c for c in (raw or []) if isinstance(c, dict)] if isinstance(raw, list) else []


def _dig(data: object, key: str) -> object:
    """A dotted key's value, or None — the one shape a `state` check reads."""
    cur = data
    for part in str(key).split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def matches_path(declared_path: str, recorded: str) -> bool:
    """Does a path the transcript recorded name the declared output?

    A run records what the action carried — relative to its own dir, or absolute — so the
    declaration is matched exactly or as the tail of the recorded path. Never the other way
    round: `state/a.json` must not be satisfied by a write to `state/a.json.bak`.
    """
    want = Path(declared_path).as_posix().strip("/")
    got = Path(recorded).as_posix().strip("/")
    return bool(want) and (got == want or got.endswith("/" + want))


def _written_this_run(check: dict, ctx: RunContext) -> tuple[bool, str]:
    """Did a file ACTION of this run write or edit the declared path?

    Read from the transcript's own account (`readmodels/fileactivity`), children included, so a
    write by a child counts for the parent's outcome and a FAILED write does not count at all.
    """
    path = str(check.get("path") or "")
    if not path:
        return True, "the declaration names no path"
    try:
        rows = file_activity(ctx.run_dir)
    except Exception as exc:                                  # never fail a finish
        log.warning("exit check: file activity unreadable (%s)", exc)
        return True, f"the run's file record could not be read ({exc})"
    for row in rows:
        if (row.get("writes") or row.get("edits")) and matches_path(
                path, str(row.get("path") or "")):
            return True, ""
    return False, f"no file action of this run wrote or edited `{path}`"


def _state(check: dict, ctx: RunContext) -> tuple[bool, str]:
    """Does a JSON state file carry the declared key, and the declared value where one is given?

    `equals: today` compares against the run's own date — the common recipe claim ("dated TODAY
    is the proof it ran") written as a check instead of as prose.
    """
    path = str(check.get("path") or "")
    if not path:
        return True, "the declaration names no path"
    target = Path(path) if Path(path).is_absolute() else Path(ctx.routine.dir) / path
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except OSError:
        return False, f"`{path}` does not exist"
    except ValueError as exc:
        return False, f"`{path}` is not readable JSON ({exc})"
    key = str(check.get("key") or "")
    if not key:
        return True, ""
    value = _dig(data, key)
    if value is None:
        return False, f"`{path}` carries no `{key}`"
    if "equals" not in check:
        return True, ""
    want = check["equals"]
    if want == "today":
        # the finish line's own definition of today, so a `date`-judged outcome and a check
        # that says "dated today" can never disagree about which day it is
        want = finishline.today().isoformat()
        return (str(value).startswith(str(want)), ""
                if str(value).startswith(str(want))
                else f"`{path}`'s `{key}` is {value!r}, not today ({want})")
    return (value == want, "" if value == want
            else f"`{path}`'s `{key}` is {value!r}, not {want!r}")


def _script(check: dict, ctx: RunContext) -> tuple[bool, str]:
    """Does the routine's own `scripts/<name>.py` exit 0?

    The run's ordinary script path (`rsched/scripts.run_script`) with the run's own jail, so a
    check script sees exactly what a `script` action of that run would see — and a script that
    cannot be run at all refutes nothing.
    """
    name = str(check.get("name") or "")
    if not name:
        return True, "the declaration names no script"
    if not scripts.exists(ctx.routine.dir, name):
        return True, f"there is no script `{name}` to check with"
    try:
        code, _out, err = scripts.run_script(
            ctx.routine.dir, name, [str(a) for a in check.get("args") or []],
            policy=sandbox.policy_for_ctx(ctx), libraries_home=ctx.server.libraries_home,
            timeout=int(check.get("timeout_s") or SCRIPT_TIMEOUT_S), seal_dir=ctx.routine.dir)
    except Exception as exc:                                  # never fail a finish
        log.warning("exit check: script %s could not run (%s)", name, exc)
        return True, f"`scripts/{name}.py` could not be run ({exc})"
    if code == 0:
        return True, ""
    tail = " ".join((err or "").split())[-160:]
    return False, f"`scripts/{name}.py` exited {code}" + (f" — {tail}" if tail else "")


_RUNNERS = {"written_this_run": _written_this_run, "state": _state, "script": _script}


def failures(ctx: RunContext, claims: list[dict]) -> list[dict]:
    """The claims whose stage's declared outputs are NOT there, as the verifier's own objection
    shape — `[{id, text, evidence, binding}]`, newest claim order kept.

    One entry per claim, naming every failed check: a run fixing one and leaving the other
    would meet the same objection again, so it reads them together. Never raises.
    """
    out: list[dict] = []
    for claim in claims:
        reasons: list[str] = []
        binding = False
        for check in declared(ctx.routine.dir, str(claim.get("stage") or "")):
            runner = _RUNNERS.get(str(check.get("check") or ""))
            if runner is None:
                continue                      # a kind this layer cannot read refutes nothing
            try:
                ok, why = runner(check, ctx)
            except Exception as exc:          # a sensor never fails a finish
                log.warning("exit check: %s raised (%s)", check.get("check"), exc)
                continue
            if not ok and why:
                reasons.append(why)
                binding = binding or bool(check.get("binding"))
        if reasons:
            out.append({"id": claim["id"], "text": claim.get("text", ""),
                        "evidence": "; ".join(reasons), "binding": binding})
    return out


def challenge_message(items: list[dict]) -> str:
    """What the run is told when a declared output is missing — and how to answer it.

    Unlike the judge's objection this one names a FILESYSTEM fact, so the answer is to produce
    the output or to correct the declaration, not to cite a turn.
    """
    lines = "\n".join(f"- [{i['id']}] {i['text']}\n  check: {i['evidence']}" for i in items)
    binding = any(i.get("binding") for i in items)
    return ("OBSERVATION (finish deferred): a stage's own declared outputs are not there — "
            "these checks read the filesystem and your run's file record, not your prose.\n"
            + lines
            + "\n\nEither produce the output and finish again, or finish again with the line "
              "accounted `unmet`/`not due` and say why. If the DECLARATION is wrong (the output "
              "moved, the stage no longer produces it), fix the `outputs:` block in that "
              "stage module and say so in your summary — a stale sensor is a defect like any "
              "other."
            + (" One of these checks is BINDING: re-asserting `met` over it records the line "
               "`unmet (check failed)` rather than disputed." if binding else ""))
