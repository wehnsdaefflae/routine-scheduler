"""`read_rule` — the only way a run sees the prose of a general rule.

There is ONE library copy, addressed by slug and read-only here; the composed prompt names each
held rule beside when it applies, so an unread rule costs nothing. Ungated: a routine must be
able to read what binds it, and may consult a rule it does not hold for the current run.
"""

from __future__ import annotations

from rsched.core.ids import is_slug
from rsched.engine.loop.run_context import RunContext
from rsched.library import docs


def do_read_rule(action: dict, ctx: RunContext) -> dict:
    """The rule `name`, or with `name: "list"` the catalog. `held` tells a rule the routine is
    bound by from one it is consulting.
    """
    name = action["name"]
    home = ctx.server.rules_home
    held = set(ctx.routine.rules)
    if name == "list":
        return {"kind": "read_rule", "name": "list",
                "rules": [{"slug": d["slug"], "summary": d["summary"],
                           "held": d["slug"] in held} for d in docs.list_docs(home)]}
    # `read_doc` joins the name onto the library dir, so a path would read any .md past the
    # run's fs jail; validation refuses one first, and this is the backstop.
    raw = docs.read_doc(home, name) if is_slug(name) else None
    if raw is None:
        return {"kind": "read_rule", "name": name, "missing": True,
                "available": docs.slugs(home)}
    body = docs.doc_body(raw).strip()
    return {"kind": "read_rule", "name": name, "content": body,
            "lines": len(body.splitlines()), "held": name in held}
