"""The CAPABILITIES prompt section — what this run can ACTUALLY do, stated up front.

The model and its context window, the action kinds usable this run, each gated kind it holds
with what that kind does, the held permissions with their conduct notes, the secrets by NAME,
the bound machines, the decision models, the spawnable workflow patterns as SLUGS and the util
catalog as an index of NAMES (`utilcatalog`). Every line keys on what the run can REACH — the
grant ∩ the workflow's kinds, never the grant alone — and every optional part fails open, so
the section never teaches a capability the engine will refuse and never costs a whole prompt.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Sequence

from rsched.core import scratch
from rsched.core.actionkinds import KINDS
from rsched.endpoints.decisions import decision_catalog
from rsched.engine.actions.kindsurface import effective_kinds
from rsched.engine.loop.run_context import RunContext
from rsched.execution import scripts
from rsched.library import docs, workflows
from rsched.machines.jobqueue import capability_note
from rsched.permissions.declarations import read_library_requires
from rsched.permissions.grantpolicy import GrantPolicy
from rsched.secrets import store as secret_store
from rsched.utils import catalog

from . import utilcatalog

#: A held permission's note is cut at a CHARACTER budget, on a line boundary — a backstop; the
#: docs are written conduct-first to fit.
PERMISSION_NOTE_MAX_CHARS = 1_000

#: The script gloss's last sentence, in both its forms: the turn between a change and the script
#: that checks it is the one most worth not spending (`engine/actions/thenscript.py`).
_THEN_SCRIPT = ("When the step right after a write_file or edit_file is running a script, put "
                'it ON the change: then_script ["<name>", ...args] runs it the moment the change '
                "lands and returns both results in ONE observation — skipped if the change fails")

_WRITE_UTIL_CONFIRM = {
    "always": "write_util (every create/revise needs the user's approval).",
    "creations": "write_util (NEW utils need approval; revisions are autonomous "
                 "once the selftest passes).",
    "never": "write_util (autonomous, selftest-gated).",
}

_WRITE_RULE_CONFIRM = {
    "always": "every write needs the user's approval",
    "creations": "NEW rules need approval, revisions do not unless the rule performs an action",
    "never": "no approval asked unless the rule performs an action",
}


def reachable_permissions(ctx: RunContext, active: Sequence[str],
                          kinds: Iterable[str]) -> list[str]:
    """The held permissions this run can actually EXERCISE, in their held order.

    A permission switches on a MEANS — its doc's `requires:` names the action kinds and reserved
    utils it turns on — and a permission whose every means the engine will refuse here teaches a
    capability that does not exist. A doc naming NO reachable means is kept (`recipe-authoring`
    gates a path, not a kind), and an unreadable library keeps everything: a missing doc narrows
    nothing.
    """
    try:
        lib = read_library_requires(ctx.server.permissions_home)
    except OSError:
        return list(active)
    usable = set(kinds)
    out = []
    for slug in active:
        req = lib.get(slug) or {}
        means = {a for a in (req.get("actions") or []) if a in KINDS}
        if req.get("utils"):
            means.add("util")
        if means and not means & usable:
            continue
        out.append(slug)
    return out


def _permission_notes(ctx: RunContext, active: list[str]) -> str:
    """The conduct notes of the held permissions that carry one — each library doc's body,
    capped. The ONLY prose a permission contributes: permissions are an enforcement surface, and
    the general rules carry the principles.
    """
    home = ctx.server.permissions_home
    chunks = []
    for slug in active:
        raw = docs.read_doc(home, slug)
        if not raw:
            continue
        body = docs.doc_body(raw).strip()
        if not body:
            continue
        if len(body) > PERMISSION_NOTE_MAX_CHARS:
            body = body[:body.rfind("\n", 0, PERMISSION_NOTE_MAX_CHARS) + 1 or
                        PERMISSION_NOTE_MAX_CHARS].rstrip() + "\n[…]"
        chunks.append(body)
    return "\n\n".join(chunks)


def _secret_notes(ctx: RunContext) -> list[str]:
    """The two secret scopes, one line each: the central store's names, and the routine's OWN
    listed apart, since those need no exposure request and shadow a central name. Names only —
    a util receives just what it declares, so nothing here can leak a value.
    """
    # Broad on purpose: an unreadable store costs these lines, never the prompt.
    try:
        provisioned = secret_store.secret_keys()
    except Exception:
        provisioned = []
    try:
        own = secret_store.routine_secret_keys(ctx.routine.slug)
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


def _where_commands_run(ctx: RunContext, kinds: Collection[str]) -> str:
    """The one line of a run whose commands are not on the host, with what differs for them. A run
    in the jail beside the engine sees no difference and is told nothing.
    """
    if ctx.routine.isolation != "vm" or not {"util", "script", "shell"} & set(kinds):
        return ""
    return ("Your commands (utils, scripts, shell) run in this instance's virtual machine, as a "
            "user of this routine's own: your folders are there under the same paths, HOME and "
            "/tmp are other ones, and the network reaches only what the operator's rule allows. "
            "File actions run on the host.")


def _scratch_line(ctx: RunContext, kinds: Collection[str]) -> str:
    """Where this run's commands keep temporary files, for a run that has commands on the host
    and a scratch folder in force. Said up front: a command that names /tmp out of habit costs
    its turn.
    """
    own = scratch.current()
    if (own is None or ctx.routine.isolation == "vm"
            or not {"util", "script", "shell"} & set(kinds)):
        return ""
    return (f"Temporary files of your commands go in this run's scratch folder, {own} (their "
            "$TMPDIR, and your file actions reach it): /tmp and /var/tmp are closed to them. It "
            "is not kept: it goes when the run is over, or a day after the run last took up "
            "work, so what must last belongs in your own folders.")


def _machine_notes(ctx: RunContext) -> str:
    """The bound remote machines, one row each, so reaching one costs no discovery turn.

    Non-secret metadata only; readiness is reported live by `remote list`. A share is advertised
    only once PROVEN live this run, and one that did not come up says so with its reason.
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
                     + ("the file actions: this routine's commands run in the virtual machine, "
                        "which does not show it)" if ctx.routine.isolation == "vm"
                        else "normal file utils)"))
        elif name in ctx.unavailable_shares:
            share = (f" · SHARE NOT MOUNTED this run ({ctx.unavailable_shares[name]}) — there "
                     f"is no mnt/{name}/ directory; move files with the remote machine's own "
                     "transfer capability instead, and do not treat any local path as its "
                     "filesystem")
        else:
            share = ""
        # An exclusive machine's queue position, read from the daemon's mirror (no SSH per run);
        # an unreachable box reads as unknown, never as free. getattr: a machine without the
        # field is not exclusive.
        queue = (capability_note(ctx.server.routines_home, name, ctx.routine.slug)
                 if getattr(mac, "exclusive", False) else "")
        rows.append(f"- {name} — {desc}{tags}{share}{queue}")
    return ("Remote machines this routine is bound to (run commands with the `remote` util — "
            "`remote list` for readiness; a mounted share means the filesystem is already "
            "local):\n" + "\n".join(rows))


def _model_line(ctx: RunContext) -> tuple[str, bool]:
    """The `Model:` line, and whether that model reads images.

    Resolved here, once, so the util catalog's multimodal note agrees with the line. A model
    that cannot be resolved is SAID, with the reason, so the run budgets conservatively.
    """
    try:
        _endpoint, ref = ctx.registry.for_model("main", ctx.routine.models, ctx.routine.efforts)
        return (f"Model: {ref.endpoint}/{ref.model} — context window ≈ "
                f"{ref.context_tokens:,} tokens. The engine archives the middle of the "
                "conversation to on-disk history, and THREE things trigger that: the prompt "
                "reaching ~60-80% of the window; a STAGE BOUNDARY, where the pass is taken "
                "whatever the size when archiving now costs less than carrying the finished "
                "stage to the run's end — on a large window that is the usual one, and it can "
                "come at a small fraction of the window; and, where this run has a token "
                "budget, a prompt over 10% of the tokens left. Archiving is lossy, so write "
                "what must survive to a file BEFORE you leave a stage, and budget your reads "
                "(large files via read_file ranges, not whole)."), bool(ref.multimodal)
    except Exception as exc:
        return (f"Model: this run's main model could not be resolved ({exc}) — its context "
                "window is UNKNOWN here, so read in ranges and keep the conversation lean "
                "rather than assuming headroom."), False


def _decision_models_line(ctx: RunContext) -> str:
    """The line naming the DECISION models this run reaches, "" when the instance has none.

    Names what the capability is, never how a call is spelled — the util's own usage states
    that. A model that fails to resolve now is left out: a run is never told about a capability
    it cannot reach.
    """
    # getattr: a server carrying no decision configuration is an unconfigured instance.
    if not getattr(ctx.server, "decision_models", None):
        return ""
    rows = [r for r in decision_catalog(ctx.server, ctx.routine.models) if "error" not in r]
    if not rows:
        return ""
    named = [f"{r['name']} ({'text + images' if r['images'] else 'text'}"
             + (f", {r['default']}" if r.get("default") else "") + ")" for r in rows]
    return ("Decision models: " + ", ".join(named) + " — a typed question put to one of these "
            "returns probabilities rather than prose; naming none, the default for the "
            "payload answers.")


def _write_util(_ctx: RunContext, g: GrantPolicy) -> str:
    return _WRITE_UTIL_CONFIRM[g.confirm] + (
        " A util is GLOBAL, for every routine — a helper only THIS "
        "routine will ever call belongs in its own scripts/, not the "
        "shared library.")


def _write_rule(_ctx: RunContext, g: GrantPolicy) -> str:
    return ("write_rule (author or revise a general rule in the shared library "
            "— a revision reaches every routine holding the rule; "
            + _WRITE_RULE_CONFIRM[g.rule_confirm] + ")")


def _script(ctx: RunContext, _g: GrantPolicy) -> str:
    """The `script` gloss: the routine's own helpers by name, or how to author the first."""
    have = scripts.list_scripts(ctx.routine.dir)
    if not have:
        return (
            "script — run this routine's own Python helpers from scripts/<name>.py "
            "(none exist yet; author one with write_file: a PEP 723 script, docstring "
            "header '<name> — <summary>' + 'net:' + 'secrets:' + 'calls:' for utils it "
            "shells out to + 'uses: rsched-api' to import rsched.api (the scheduler's own "
            "config, vocabulary and run readers) + 'informational-exits: 2' for a non-zero "
            "exit that is an ANSWER not a failure, then call it with the script action). "
            "When you notice a repeating deterministic sub-step (fetch, parse, "
            "compute, render), write a PERSISTENT script for it instead of redoing it by "
            "hand — it runs inside your sandbox (a venv only when it declares PEP 723 "
            "deps), survives this run, and future runs call it for free. Placement test: "
            "a script is for THIS routine only — capability another routine could reuse "
            "belongs in the shared library as a util instead. " + _THEN_SCRIPT)
    return (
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
          "one is refused. The scheduler's own config, vocabulary and run readers: "
          "'uses: rsched-api' there, then import rsched.api. "
          "Placement test: a script is for THIS routine only — capability "
          "another routine could plausibly reuse belongs in the shared "
          "library as a util instead. " + _THEN_SCRIPT)


#: What each GATED kind is, in the order the section names them — a sentence, or a function of
#: the run for a kind whose gloss depends on its approval dial or on what the routine holds.
_GATED_KINDS: dict[str, str | Callable[[RunContext, GrantPolicy], str]] = {
    "write_util": _write_util,
    "remove_util": ("remove_util (delete a global util the library no longer needs; "
                    "refused while another util still calls it)"),
    "write_rule": _write_rule,
    "shell": ("shell (run an ad-hoc command on the host — the ESCAPE HATCH "
              "around the util library; hold it, use it for the one-off, and "
              "turn anything you run twice into a util or a scripts/ helper)"),
    "schedule_run": ("schedule_run (arm/cancel a one-shot future run of this routine "
                     "or another)"),
    "script": _script,
    "create_routine": ("create_routine (graduate THIS conversation into a new scheduled "
                       "routine — the only way a routine is created)"),
    "manage_lane": ("manage_lane (create/update/delete/order/schedule/fire routine "
                    "LANES from this conversation — the routines page's lane rows as "
                    "an action; `cron` sets the lane schedule, no operator needed. It "
                    "reaches the TEMPORAL axis only: when a set of routines fires and "
                    "in what order. What a routine may reach — its settings, its roots, "
                    "the stores it shares — is its own config, which no run writes: "
                    "propose such a change with ask_user + config_patch instead)"),
}


def _grant_blocks(ctx: RunContext, g: GrantPolicy, kinds: Collection[str]) -> list[str]:
    """What the user's grants add: the gated kinds held, the reserved utils, the run history,
    the held permissions and their conduct notes, and what was granted for this run alone.
    """
    held = [gloss if isinstance(gloss, str) else gloss(ctx, g)
            for kind, gloss in _GATED_KINDS.items() if kind in kinds]
    held += [f"reserved util {u!r}" for u in sorted(g.utils)]
    if g.run_history != "none":
        held.append("read previous runs under runs/ "
                    + ("(the last run only)" if g.run_history == "last" else "(all of them)"))
    active = reachable_permissions(ctx, g.active, kinds)
    blocks = ["Capabilities enabled (user-set, engine-enforced): "
              + ("; ".join(held) if held else "(none beyond the base kinds)")
              + ". Held permissions (conduct notes below): "
              + (", ".join(active) if active else "(none)") + "."]
    if g.granted_now:
        # A once-grant is narrower than the run: one matching action spends it.
        once = ctx.granted_once
        blocks.append("Granted for THIS RUN only (user approvals, kept for its "
                      "later replies; a new run re-asks): "
                      + ", ".join(e + " (one action only)" if e in once else e
                                  for e in sorted(g.granted_now)) + ".")
    if notes := _permission_notes(ctx, active):
        blocks.append(notes)
    return blocks


#: Said only when the routine's `charts` setting is on. The console renders a live artifact
#: whatever this says — the setting decides whether the run is TAUGHT the form. The frame is
#: sandboxed with no same-origin access, which is why the document may carry its own script.
_CHARTS = (
    "Interactive diagrams and charts: write a self-contained HTML document as "
    "`artifacts/<name>.live.html`, or a ```live fenced block in a reply whose body is "
    'Mermaid source, a Vega-Lite JSON spec or a graph `{"elements": [...]}` '
    "(Cytoscape), and the console renders it inline in a sandboxed frame (scripts yes, "
    "no access to the console or its token); a document loads the same renderers from "
    "/vendor/mermaid/mermaid.min.js, /vendor/vega/{vega,vega-lite,vega-embed}.min.js "
    "and /vendor/cytoscape/cytoscape.min.js.\n"
    "The frame's origin is opaque: localStorage and sessionStorage THROW there and "
    "navigator.clipboard is refused, so an interactive page hands work back at the reader's "
    "click — a blob download (a document may; a fence may not), a selectable textarea, and "
    'document.execCommand("copy") inside the click handler. Never autosave to localStorage.')


def _workflow_patterns(ctx: RunContext) -> str:
    """The patterns a child may run, SLUGS ONLY: a description is one read away, and the child's
    own prompt carries the pattern whole, so a wrong pick is still correctable.
    """
    try:
        patterns = list(workflows.list_workflows(ctx.server.libraries_home))
    except Exception:       # an unreadable library costs this line, never the prompt
        patterns = []
    if not patterns:
        return ""
    return ("Workflow patterns for child/detach — pick the one matching "
            "the CHILD's purpose, never reflexively the default; what each covers "
            "is in the library (workflows/<slug>), read it when the choice is not "
            "obvious from the name:\n"
            + ", ".join(w["slug"] for w in patterns))


def capabilities_digest(ctx: RunContext, allowed_kinds: set[str] | None = None) -> str:
    """The section's body, its blocks in prompt order. Exact util usage is not here: it comes
    from `util name=list` at call time.
    """
    g = ctx.grants
    kinds = effective_kinds(allowed_kinds, g)
    model_line, multimodal = _model_line(ctx)
    parts = [model_line,
             "Action kinds usable this run: " + ", ".join(kinds) + ". Anything else is "
             "rejected by the engine before it becomes a turn.",
             _where_commands_run(ctx, kinds), _scratch_line(ctx, kinds)]
    # A decision model and a bound machine are both reached through a util, so a run that
    # cannot call one is told about neither — the reach test the permissions take.
    if "util" in kinds:
        parts.append(_decision_models_line(ctx))
    if g is not None:
        parts += _grant_blocks(ctx, g, kinds)
    # getattr: a routine without the setting has it off.
    if getattr(ctx.routine, "charts", False):
        parts.append(_CHARTS)
    parts += _secret_notes(ctx)
    if "util" in kinds:
        parts.append(_machine_notes(ctx))
    if {"child", "detach"} & set(kinds):
        parts.append(_workflow_patterns(ctx))
    parts.append(utilcatalog.util_catalog_block(catalog.list_utils(ctx.server.libraries_home),
                                               kinds, g, multimodal=multimodal))
    return "\n\n".join(part for part in parts if part)
