"""The CAPABILITIES prompt section — what this run can ACTUALLY do, stated up front:
model + context window, the action kinds usable this run, the held permissions with their
short conduct notes, the spawnable workflow patterns as SLUGS, and the util catalog as an
INDEX of NAMES (`engine/utilcatalog`, which owns it).

Both catalogs are an index, not descriptions: a util's summary and a pattern's description are
one call away (`util name=search` / `util name=list`, the library's `workflows/<slug>`).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from rsched.engine.loop.run_context import RunContext

#: A held permission's note is cut at a CHARACTER budget, on a line boundary — a backstop; the
#: docs are written conduct-first to fit.
PERMISSION_NOTE_MAX_CHARS = 1_000

#: The script gloss's last sentence, in both its forms (engine/actions/thenscript.py): the turn
#: between a change and the script that checks it is the one most worth not spending.
_THEN_SCRIPT = ("When the step right after a write_file or edit_file is running a script, put "
                'it ON the change: then_script ["<name>", ...args] runs it the moment the change '
                "lands and returns both results in ONE observation — skipped if the change fails")


def reachable_permissions(ctx: RunContext, active: Sequence[str],
                          kinds: Iterable[str]) -> list[str]:
    """The held permissions this run can actually EXERCISE, in their held order.

    A permission is a switch over a MEANS — a doc's `requires:` names the action kinds and the
    reserved utils holding it turns on — and a run is offered the kinds its workflow allows
    (`engine/reviseleg.LEG_KINDS` narrows a revise leg to six). Naming a permission whose every
    means the engine will refuse teaches a capability that does not exist here, so the same test
    `cap_bits` applies — the grant ∩ the workflow's kinds, never the grant alone.

    A doc naming NO reachable means is kept: `recipe-authoring` requires `write_recipe`, which
    gates the recipe PATH rather than any kind, and it is the one permission a revise leg holds
    for its whole purpose. An unreadable library keeps everything, so a missing doc narrows
    nothing.
    """
    from rsched.engine.actions.actionschema import KINDS
    from rsched.permissions.declarations import read_library_requires

    try:
        lib = read_library_requires(ctx.server.permissions_home)
    except OSError:
        return list(active)
    out = []
    for slug in active:
        req = lib.get(slug) or {}
        means = {a for a in (req.get("actions") or []) if a in KINDS}
        if req.get("utils"):
            means.add("util")
        if means and not means & set(kinds):
            continue
        out.append(slug)
    return out


def _permission_notes(ctx: RunContext, active: list[str]) -> str:
    """Usage notes for the held permissions that carry one — the library permission's body,
    capped. This is the ONLY prose a permission contributes to the prompt (permissions are
    an enforcement surface, not standards); the general RULES carry the principles.
    """
    from rsched.library import library_docs

    home = ctx.server.permissions_home
    chunks = []
    for slug in active:
        raw = library_docs.read_doc(home, slug)
        if not raw:
            continue
        body = library_docs.doc_body(raw).strip()
        if not body:
            continue
        if len(body) > PERMISSION_NOTE_MAX_CHARS:
            body = body[:body.rfind("\n", 0, PERMISSION_NOTE_MAX_CHARS) + 1 or
                        PERMISSION_NOTE_MAX_CHARS].rstrip() + "\n[…]"
        chunks.append(body)
    return "\n\n".join(chunks)


def _secret_notes(ctx: RunContext) -> list[str]:
    """The two secret scopes, as CAPABILITIES lines.

    The NAMES in the central store (D46), so a run need not probe; the routine's OWN names
    (D103) listed apart, since they need no exposure request and shadow a central name. Names
    only — a util receives just what it declares, so nothing here can leak a value.
    """
    try:
        from rsched.secrets.secrets import routine_secret_keys, secret_keys

        provisioned = secret_keys()
    except Exception:
        provisioned = []
    try:
        own = routine_secret_keys(ctx.routine.slug)
    except Exception:
        own = []
    out = []
    if provisioned:
        out.append(
            "Secrets provisioned in the central store (NAMES only — a run never sees a secret's "
            "VALUE; a util receives one only if it DECLARES the var on its `secrets:` header): "
            + ", ".join(provisioned) + ".")
    if own:
        out.append(
            "Secrets that are THIS ROUTINE's own (NAMES only, same declared-only rule): "
            + ", ".join(own) + ". These are already exposed to you — never file an access "
            "request for them; where a name also exists centrally, yours is what a util gets.")
    return out


def _machine_notes(ctx: RunContext) -> str:
    """The bound remote machines, one row each — a resource the run acts on via the `remote`
    util, named here so it costs no discovery turn. Non-secret metadata only; readiness
    (key/host-key set) is reported live by `remote list`.

    The SHARE half reports what this run actually HAS: a share is advertised only once proven
    live, and one that did not come up says so with its reason.
    """
    bound = ctx.routine.machines
    if not bound:
        return ""
    catalog = ctx.server.machines
    rows = []
    for name in bound:
        mac = catalog.get(name)
        if mac is None:
            rows.append(f"- {name} — (not in the instance catalog; ask the user to add it)")
            continue
        desc = mac.description or f"{mac.user}@{mac.host}"
        tags = f" [{', '.join(mac.tags)}]" if mac.tags else ""
        if name in ctx.mounted_shares:
            share = (f" · files mounted at mnt/{name}/ (read/write remote files there with "
                     "normal file utils)")
        elif name in ctx.unavailable_shares:
            share = (f" · SHARE NOT MOUNTED this run ({ctx.unavailable_shares[name]}) — there "
                     f"is no mnt/{name}/ directory; move files with the remote machine's own "
                     "transfer capability instead, and do not treat any local path as its "
                     "filesystem")
        else:
            share = ""
        # An exclusive machine's queue position, read from the daemon's mirror (no SSH per run);
        # an unreachable box reads as unknown, never as free.
        queue = ""
        # getattr: a machine stub without the field is simply not exclusive
        if getattr(mac, "exclusive", False):
            from rsched.machines.jobqueue import capability_note
            queue = capability_note(ctx.server.routines_home, name, ctx.routine.slug)
        rows.append(f"- {name} — {desc}{tags}{share}{queue}")
    return ("Remote machines this routine is bound to (run commands with the `remote` util — "
            "`remote list` for readiness; a mounted share means the filesystem is already "
            "local):\n" + "\n".join(rows))


def capabilities_digest(ctx: RunContext, allowed_kinds: set[str] | None = None) -> str:
    """What this run can ACTUALLY do, stated up front: model + context window, the action
    kinds usable this run (workflow tools ∩ grants), the held permissions with their
    capability notes, and the util catalog. Exact usage flags come from `util name=list`.
    """
    from rsched.engine.actions.kindsurface import effective_kinds
    from rsched.utils import utils_lib

    from . import utilcatalog

    parts: list[str] = []
    # read where the main model is resolved, so the catalog's multimodal note agrees with the
    # "Model:" line; unresolvable stays False (the engine's refusal enforces vision anyway).
    multimodal = False
    try:
        _endpoint, ref = ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)
        multimodal = bool(ref.multimodal)
        parts.append(f"Model: {ref.endpoint}/{ref.model} — context window ≈ "
                     f"{ref.context_tokens:,} tokens; the engine archives the middle of "
                     "the conversation to on-disk history at ~60-80% of that, so budget your "
                     "reads (large files via read_file ranges, not whole).")
    except Exception as exc:
        # Never drop the line silently: say the window is unknown and why, so the run budgets
        # conservatively and the fault is legible.
        parts.append(f"Model: this run's main model could not be resolved ({exc}) — its context "
                     "window is UNKNOWN here, so read in ranges and keep the conversation lean "
                     "rather than assuming headroom.")
    g = ctx.grants
    kinds = effective_kinds(allowed_kinds, g)
    parts.append("Action kinds usable this run: " + ", ".join(kinds) + ". Anything else is "
                 "rejected by the engine before it becomes a turn.")
    # The DECISION models this run reaches. Since D288 that capability travels by util rather
    # than by a kind of its own, so the line is gated on `util` — the route to it — and names
    # what it is rather than how to spell the call, which the util's own usage states.
    if "util" in kinds:
        from .decisioncatalog import catalog_line
        if line := catalog_line(ctx.server, ctx.routine.models):
            parts.append(line + " — a typed question put to one of these returns "
                         "probabilities rather than prose; naming none, the default for the "
                         "payload answers.")
    if g is not None:
        cap_bits = []
        # Each line keys on `kinds` (grant ∩ the workflow's `tools:`), never the grant alone.
        if "write_util" in kinds:
            placement = (" A util is GLOBAL, for every routine — a helper only THIS "
                         "routine will ever call belongs in its own scripts/, not the "
                         "shared library.")
            cap_bits.append({
                "always": "write_util (every create/revise needs the user's approval).",
                "creations": "write_util (NEW utils need approval; revisions are autonomous "
                             "once the selftest passes).",
                "never": "write_util (autonomous, selftest-gated).",
            }[g.confirm] + placement)
        if "remove_util" in kinds:
            cap_bits.append("remove_util (delete a global util the library no longer needs; "
                            "refused while another util still calls it)")
        if "write_rule" in kinds:
            # named like the other gated kinds, with its OWN approval dial
            cap_bits.append("write_rule (author or revise a general rule in the shared library "
                            "— a revision reaches every routine holding the rule; " + {
                                "always": "every write needs the user's approval",
                                "creations": "NEW rules need approval, revisions do not",
                                "never": "no approval asked",
                            }[g.rule_confirm] + ")")
        if "shell" in kinds:
            cap_bits.append("shell (run an ad-hoc command on the host — the ESCAPE HATCH "
                            "around the util library; hold it, use it for the one-off, and "
                            "turn anything you run twice into a util or a scripts/ helper)")
        if "schedule_run" in kinds:
            cap_bits.append("schedule_run (arm/cancel a one-shot future run of this routine "
                            "or another)")
        if "script" in kinds:
            from rsched.execution import scripts
            have = scripts.list_scripts(ctx.routine.dir)
            if have:
                cap_bits.append(
                    "script — run this routine's OWN persistent helper scripts (scripts/, "
                    "deterministic work only — no model access inside): "
                    + "; ".join(f"{s['name']} ({s['summary']})" if s["summary"] else s["name"]
                                for s in have)
                    + ". When you notice a repeating deterministic sub-step (fetch, parse, "
                      "compute, render), STOP redoing it by hand: write_file a new "
                      "scripts/<name>.py once and call it every time after — it persists "
                      "across runs, costs no model work, and stays under your control. "
                      "A script may use utils it DECLARES on its docstring 'calls:' line "
                      "(their secrets and network fold into its sandbox); an undeclared "
                      "one is refused. "
                      "Placement test: a script is for THIS routine only — capability "
                      "another routine could plausibly reuse belongs in the shared "
                      "library as a util instead. " + _THEN_SCRIPT)
            else:
                cap_bits.append(
                    "script — run this routine's own Python helpers from scripts/<name>.py "
                    "(none exist yet; author one with write_file: a PEP 723 script, docstring "
                    "header '<name> — <summary>' + 'net:' + 'secrets:' + 'calls:' for utils it "
                    "shells out to + 'informational-exits: 2' for a documented non-zero exit "
                    "that is an ANSWER not a failure, then call it with the script action). "
                    "When you notice a repeating deterministic sub-step (fetch, parse, "
                    "compute, render), write a PERSISTENT script for it instead of redoing it by "
                    "hand — it runs inside your sandbox (a venv only when it declares PEP 723 "
                    "deps), survives this run, and future runs call it for free. Placement test: "
                    "a script is for THIS routine only — capability another routine could reuse "
                    "belongs in the shared library as a util instead. " + _THEN_SCRIPT)
        if "create_routine" in kinds:
            cap_bits.append("create_routine (graduate THIS conversation into a new scheduled "
                            "routine — the only way a routine is created)")
        if "manage_lane" in kinds:
            cap_bits.append("manage_lane (create/update/delete/order/schedule/fire routine "
                            "LANES from this conversation — the routines page's lane rows as "
                            "an action; `cron` sets the lane schedule, no operator needed. It "
                            "reaches the TEMPORAL axis only: when a set of routines fires and "
                            "in what order. What a routine may reach — its settings, its roots, "
                            "the stores it shares — is its own config, which no run writes: "
                            "propose such a change with ask_user + config_patch instead)")
        cap_bits += [f"reserved util {u!r}" for u in sorted(g.utils)]
        if g.run_history != "none":
            cap_bits.append("read previous runs under runs/ "
                            + ("(the last run only)" if g.run_history == "last"
                               else "(all of them)"))
        active = reachable_permissions(ctx, g.active, kinds)
        parts.append("Capabilities enabled (user-set, engine-enforced): "
                     + ("; ".join(cap_bits) if cap_bits else "(none beyond the base kinds)")
                     + ". Held permissions (conduct notes below): "
                     + (", ".join(active) if active else "(none)") + ".")
        if g.granted_now:
            # a once-grant (D65) is narrower than the run: one matching action spends it
            once = ctx.granted_once
            parts.append("Granted for THIS RUN only (user approvals, kept for its "
                         "later replies; a new run re-asks): "
                         + ", ".join(e + " (one action only)" if e in once else e
                                     for e in sorted(g.granted_now)) + ".")
        notes = _permission_notes(ctx, active)
        if notes:
            parts.append(notes)
    if getattr(ctx.routine, "charts", False):
        # ONE line, and only when the setting is on. The console renders a live artifact
        # whatever this says — the setting decides whether the run is TAUGHT the form, so an
        # old transcript reads the same either way. The frame is sandboxed with no same-origin
        # access, which is why the document may carry its own script at all.
        parts.append(
            "Interactive diagrams and charts: write a self-contained HTML document as "
            "`artifacts/<name>.live.html`, or a ```live fenced block in a reply whose body is "
            'Mermaid source, a Vega-Lite JSON spec or a graph `{"elements": [...]}` '
            "(Cytoscape), and the console renders it inline in a sandboxed frame (scripts yes, "
            "no access to the console or its token); a document loads the same renderers from "
            "/vendor/mermaid/mermaid.min.js, /vendor/vega/{vega,vega-lite,vega-embed}.min.js "
            "and /vendor/cytoscape/cytoscape.min.js.")
    parts.extend(_secret_notes(ctx))
    # The machines are reached through the `remote` util, so a run that cannot call one is not
    # told what it is bound to — the same reach test the permissions take.
    if "util" in kinds and (machines := _machine_notes(ctx)):
        parts.append(machines)
    if {"child", "detach"} & set(kinds):
        try:
            from rsched.library.workflows.library import list_workflows

            patterns = list(list_workflows(ctx.server.libraries_home))
        except Exception:
            patterns = []
        if patterns:
            # SLUGS ONLY: descriptions are one read away, and the child's own prompt carries the
            # pattern whole, so a wrong pick is still correctable.
            parts.append("Workflow patterns for child/detach — pick the one matching "
                         "the CHILD's purpose, never reflexively the default; what each covers "
                         "is in the library (workflows/<slug>), read it when the choice is not "
                         "obvious from the name:\n"
                         + ", ".join(w["slug"] for w in patterns))
    parts.append(utilcatalog.util_catalog_block(utils_lib.list_utils(ctx.server.libraries_home),
                                               kinds, g,
                                               multimodal=multimodal))
    return "\n\n".join(parts)
