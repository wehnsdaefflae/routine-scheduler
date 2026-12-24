"""One workflow PATTERN file: parsed, and rendered to the recipe markdown a run reads.

A pattern is Python that DEPICTS a routine's control flow and is never imported or executed:
everything is read with `ast`. It carries a `META` dict, `PHASES`, a `DONE_WHEN` list of
`"dN · <step> — <outcome>"` lines naming what one finished run leaves behind, a `main()` whose
body is the per-run flow, and dummy imports naming the parameters and action kinds it uses.
"""

from __future__ import annotations

import ast

import frontmatter

REQUIRED_META = ("name", "slug", "description", "when_to_use", "version")

#: The dummy module a pattern imports its action kinds from.
ACTIONS_MODULE = "routine.actions"
#: The top-level names whose values are read.
_LITERALS = ("META", "PHASES", "DONE_WHEN", "CHECKS")


def parse_py(source: str) -> dict:
    """The pattern's META keys plus `phases`, `done_when`, `checks`, `action_imports` (the kinds
    its dummy import names) and `has_main`. Raises SyntaxError on invalid Python, and ValueError
    when META is missing or one of the four literals is not a plain one.
    """
    tree = ast.parse(source)
    literals: dict[str, object] = {}
    funcs: list[str] = []
    action_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(node.name)
        elif isinstance(node, ast.ImportFrom) and node.module == ACTIONS_MODULE:
            action_imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in _LITERALS:
                    literals[target.id] = _literal(node.value, target.id)
    meta, done_when = literals.get("META"), literals.get("DONE_WHEN")
    if not isinstance(meta, dict):
        # ValueError, not TypeError: it is what every caller catches as "not a pattern file"
        raise ValueError("no `META = {...}` dict literal found")  # noqa: TRY004
    out = dict(meta)
    out["phases"] = literals.get("PHASES")
    out["done_when"] = [str(x) for x in done_when] if isinstance(done_when, list) else []
    out["checks"] = literals.get("CHECKS")       # raw: `lint.workflows.check_problems` judges it
    out["action_imports"] = action_imports
    out["has_main"] = "main" in funcs
    return out


def _literal(node: ast.expr, name: str) -> object:
    """A top-level literal's value, or ValueError whatever literal_eval raised: an unhashable key
    is a TypeError and a too deep nesting a RecursionError, and callers catch ValueError only.
    """
    try:
        return ast.literal_eval(node)
    except (TypeError, RecursionError) as exc:
        raise ValueError(f"{name} is not a plain literal ({exc})") from exc


def _step_order(tree: ast.Module) -> list[str]:
    """The step functions `main()` itself calls, in call-site order. Only those are steps: a
    helper a step calls is detail, and listing one would hand the run plumbing as work.
    """
    defined = {node.name for node in tree.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    main = next((node for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                 and node.name == "main"), None)
    if main is None:
        return []
    # by source position: ast.walk is breadth-first and would put a branch's calls out of order
    calls = sorted((node.lineno, node.col_offset, node.func.id) for node in ast.walk(main)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in defined and node.func.id != "main")
    order: list[str] = []
    for *_, name in calls:
        if name not in order:
            order.append(name)
    return order


def _docstrings(tree: ast.Module) -> dict[str, str]:
    """Function name → its first docstring line, for every documented top-level function."""
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first = (ast.get_docstring(node) or "").strip().split("\n")[0].strip()
            if first:
                out[node.name] = first
    return out


def render_markdown(source: str, meta: dict, *, done_when: list[str] | None = None,
                    never: list[str] | None = None) -> str:
    """A pattern as the BODY of a routine's main.md, with no model call: `## Run flow`,
    `## Phases`, `## Done when` and `## Never`. The recipe has no stage modules here, so a
    DONE_WHEN line keeps its outcome and drops its step. The person's own `done_when` lines
    follow the pattern's and `never` is theirs whole, so a fallback build loses none of their
    words.
    """
    phases = meta.get("phases") or []
    phase_lines = ("\n".join(f"- {p}" for p in phases) if phases
                   else "- steady — no cross-run milestones")
    # the steps lead as prose, so a weak model can follow them without parsing the source below
    step_lines = []
    try:
        tree = ast.parse(source)
        docs = _docstrings(tree)
        names = _step_order(tree)
        # with no main(), or one that inlines everything, every documented function is a step
        step_lines = [f"- **{name}** — {docs[name]}"
                      for name in (names or [n for n in docs if n != "main"])
                      if name in docs]
    except SyntaxError:
        pass
    steps_md = ("\nThe steps (act each out as engine actions, in the order + control flow "
                "of `main()`):\n"
                + "\n".join(step_lines) + "\n") if step_lines else ""
    fence = "```"
    return (
        "## Run flow\n"
        "Follow the control-flow PATTERN below. It is written as Python for precision — "
        "you do NOT\n"
        "execute it; you ACT IT OUT in engine actions, following its branches, loops and\n"
        "error handling. A function call like `write_file(path, content)` means emit a "
        "`write_file`\n"
        "ACTION with those fields (per the ACTION SCHEMA) — never put a call's arguments "
        "at the top\n"
        "level of the action. The dummy imports name this routine's parameters; each function's\n"
        "docstring is that step's detail.\n"
        f"{steps_md}\n"
        f"{fence}python\n{source.strip()}\n{fence}\n\n"
        "## Phases\n"
        'Track the current phase in `state/phase.json` as `{"phase": "...", "note": "..."}`.\n'
        f"{phase_lines}\n"
        + _done_when_section([*(meta.get("done_when") or []), *(done_when or [])])
        + ("\n## Never\n\n" + "\n".join(f"- {line}" for line in never) + "\n"
           if never else "")
    )


def dump_markdown(meta: dict, body: str) -> str:
    """Metadata and a markdown body as one document, key order kept and one trailing newline —
    the writer-side counterpart of `frontmatter.parse`, so what is written reads back.
    """
    post = frontmatter.Post(body.strip())
    post.metadata = dict(meta)
    return frontmatter.dumps(post, sort_keys=False) + "\n"


def _done_when_section(lines: list[str]) -> str:
    """`## Done when` from outcome lines, renumbered d1… and without steps; "" for none."""
    outcomes = [str(x).split(" — ", 1)[-1].strip() for x in lines if str(x).strip()]
    if not outcomes:
        return ""
    return "\n## Done when\n\n" + "\n".join(f"- d{i} — {o}"
                                           for i, o in enumerate(outcomes, 1)) + "\n"
