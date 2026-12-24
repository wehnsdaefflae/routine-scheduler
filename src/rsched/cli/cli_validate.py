"""`rsched validate` — is the config on THIS instance well-formed, coherent and FLYABLE?

Split out of `cli.py` (over the repo's size bar, so it may only shrink — the same split F746
made for `abort`/`drain` into `cli_runctl.py`). It is one command but four independent
questions, which is why it outgrew its home:

1. is every file well-formed (`load_routine`'s own problems)?
2. do the stored MODEL NAMES still exist in the catalog (`rolecatalog` — the loader cannot see it)?
3. can each role's chain actually FAIL OVER (`conformance`, R2196)? — and is its claim verifier
   a different model from the one it judges, and has that model passed the judge eval set
   (`verifier_model`, NOTES)?
4. is the SETUP coherent (`readmodels.surface`) and does the RECIPE still hold together
   (`workflows.recipelint`) — reported, never fatal — and does its CONTRACT name only the task
   (`recipelint.recipe_errors`) — fatal?

Only a blocking row fails the command: an interrupt, a note or a recipe phrasing is reported and
leaves the exit code green, because a check that turned a phrasing into a failed command would be
switched off inside a week. A recipe CONTRACT defect is the exception, and is no phrasing: a
Done-when line about nothing but the run's own record, or a step telling the run to write the
ledger, buys bookkeeping on every run, so it prints `FAIL  recipe ·` and counts.
"""

from __future__ import annotations

from rsched.config import load_server_config
from rsched.core.paths import expand


def _routine_dir(server, slug_or_path: str):
    p = expand(slug_or_path)
    if p.is_dir() and (p / "routine.yaml").exists():
        return p
    return server.routines_home / slug_or_path


def cmd_validate(args) -> int:
    from rsched.config import load_routine

    server, sproblems = load_server_config()
    total = list(sproblems)
    for line in total:
        print(f"server config: {line}")
    targets = ([_routine_dir(server, args.routine)] if args.routine else
               sorted(p for p in server.routines_home.iterdir()
                      if p.is_dir() and not p.name.startswith("."))
               if server.routines_home.is_dir() else [])
    from rsched.config.conformance import chain_problems
    from rsched.config.rolecatalog import roles_problem
    from rsched.lint import toolbaseline
    from rsched.lint.recipelint import recipe_errors, recipe_notes
    from rsched.scheduling.gates import gateheader
    from rsched.setup.remedies import surface_lines
    from rsched.setup.surface import routine_surface

    from .verifier_model import shared_verifier_problem, unscored_judge_problem

    # R4053: a membership test against an EMPTY catalog fails for EVERYONE. Composing the
    # catalog needs `secrets.env`, which a run's sandbox deliberately cannot read (Errno 13), so
    # `validate` run from inside a run called every routine in the fleet PROBLEMS over model
    # names the instance serves — ~30 false accusations shaped exactly like the real fatal
    # defect F643 exists to catch, with the cause printed below them as an aside. A check that
    # cannot establish its fact SAYS SO instead of asserting the negative, which is what
    # `postdeploy.model_chain_depth` already does with its `read` flag. Said once, at the top.
    catalog_read = bool(getattr(server, "models", None))
    if not catalog_read:
        print("server config: the model catalog is empty or could not be read — model names "
              "not checked (composing it needs secrets.env, which a sandboxed run cannot read; "
              "run this from an unjailed shell for the real check)")
    for d in targets:
        cfg, problems = load_routine(d)
        # The STANDING roles: the loader cannot see the catalog, a stored name goes stale when
        # the catalog is renamed underneath it, and the write edge that checked it is long past
        # (F643 — two runs died at boot on a `Sonnet` that was valid when taken)
        if catalog_read and cfg and (role_problem := roles_problem(server, cfg.models)):
            problems.append(role_problem)
        # …and whether each role's chain can actually FAIL OVER (R2196,
        # rsched/config/conformance.py): a name that resolves still ends the run if it has no
        # fallback, or if every member of its chain shares one credential — the 2026-09-14 shape,
        # checkable with no network call. REPORTED, NOT COUNTED, like the setup notes and the recipe
        # notes below: whether a single-domain chain is acceptable is a judgement about THIS
        # instance's providers (a one-provider instance has no other domain to reach), and a check
        # that turned that judgement into a failed command would be switched off inside a week.
        # Making it fatal is the operator's call, filed as a decision by the run that built this.
        # All three read `server.models` and go SILENT when it is empty — so without the catalog
        # they report a clean bill they never checked (postdeploy's own words: a chain check
        # reporting zero problems because it saw zero models "reads exactly like a healthy fleet").
        # Skipped with the membership test, under the one line above.
        chains = chain_problems(server, cfg.models) if cfg and catalog_read else []
        # …and whether its claim verifier is a second model at all (rsched/cli/verifier_model.py)
        judge = shared_verifier_problem(server, cfg.models) if cfg and catalog_read else None
        unscored = (unscored_judge_problem(server, cfg.models)      # D259
                    if cfg and catalog_read else None)
        # Setup COHERENCE is a second, independent question from "is the file well-formed":
        # a routine can parse perfectly and still hold a rule that tells it to publish into a
        # directory it cannot write. Only a blocking row fails the command — an interrupt or a
        # note is reported and does not turn the exit code red.
        lines: list[str] = []
        if cfg:
            try:
                lines = surface_lines(routine_surface(server, cfg))
            except (OSError, ValueError) as exc:      # a broken library must not fail validate
                lines = [f"NOTE  setup surface unavailable: {exc}"]
        # And a third question: does the RECIPE still hold together (F516)? The config can be
        # perfect and the setup complete while main.md routes to a stage somebody renamed. It
        # is reported and never counted — a recipe is a hand-tuned document, and a check that
        # turned a phrasing into a failed command would be switched off inside a week.
        recipe: list[str] = []
        contract: list[str] = []
        if cfg:
            recipe = recipe_notes(d, cfg.capabilities)
            # The note half of the tool-name order has a FLOOR (R4230): a recipe the baseline
            # does not name may carry no finding at all, and one it names may never gain one.
            # The notes above stay notes — this counts them.
            contract = recipe_errors(d) + toolbaseline.breaches(d.name, d)
        # Can its GATE be prepared? An unpreparable admission predicate fails the fire before
        # turn 0, so a routine whose header admission will refuse is not flyable however
        # well-formed its file is — and the fire that finds out is the first one no built-in
        # reason admits, which can be many days after the header was written.
        gate: list[str] = []
        if cfg and gateheader.asks_a_script(cfg):
            gate = [f"its run gate cannot be prepared: {line}"
                    for line in gateheader.header_problems(d, server.libraries_home)]
        blocking = [ln for ln in lines if ln.startswith("FAIL")]
        status = ("ok" if cfg and not problems and not blocking and not contract and not gate
                  else "PROBLEMS")
        print(f"{d.name}: {status}")
        for pr in problems:
            print(f"  - {pr}")
        for ln in gate:
            print(f"  FAIL  gate · {ln}")
        for ln in lines:
            print(f"  {ln}")
        for ln in chains:
            print(f"  NOTE  failover · {ln}")
        if judge:
            print(f"  NOTE  verifier · {judge}")
        if unscored:
            print(f"  NOTE  verifier · {unscored}")
        for ln in contract:
            print(f"  FAIL  recipe · {ln}")
        for ln in recipe:
            print(f"  NOTE  recipe · {ln}")
        total.extend(problems)
        total.extend(blocking)
        total.extend(contract)
        total.extend(gate)
    for line in _instance_problems(server):
        print(f"instance: {line}")
    return 1 if total else 0


def _instance_problems(server) -> list[str]:
    """Coherence checks that belong to no single routine, so no routine's surface can see them.

    A LANE is the case twice over. A scheduled lane with no members fires nothing on every tick
    of its cron, forever, leaving a `lane_chain_done: 0 of 0 members ran` in the health stream that
    reads exactly like a lane whose members all completed. Two of them had been running empty
    for weeks. And a lane naming a slug that is not a routine is a DANGLING REFERENCE: routines
    are deleted out of band, so no cascade removes them from the store, the chain logs a
    warning and skips them, and the only other trace is an `unknown routine(s)` the console
    used to raise over the WHOLE membership (F442).

    Reported, never fatal — an empty lane is a normal intermediate state while you are building
    one; a phantom member is stale bookkeeping.
    """
    from rsched.config.conformance import system_model_problems
    from rsched.fleet import lanes as lanes_mod

    # The server's own pointers are the fallbacks behind every role a routine leaves unset —
    # `system_model` for any role, `system_tool_call_model` for `tool_call` (D230) — so an
    # unresolvable or single-domain one is a FLEET condition no routine's surface can see.
    model = system_model_problems(server)
    try:
        all_lanes = lanes_mod.list_lanes(server.routines_home)
    except OSError:
        return model
    live = ({p.name for p in server.routines_home.iterdir() if (p / "routine.yaml").is_file()}
            if server.routines_home.is_dir() else set())
    empty = [f"lane {ln['name']!r} ({ln['id']}) has a schedule ({ln['cron']!r}) but no members "
             "— it fires nothing on every tick"
             for ln in all_lanes if ln.get("cron") and not lanes_mod.member_slugs(ln)]
    phantom = [f"lane {ln['name']!r} ({ln['id']}) names {slug!r}, which is not a routine — "
               "the chain skips it every fire; remove it from the lane"
               for ln in all_lanes for slug in lanes_mod.member_slugs(ln) if slug not in live]
    return model + empty + phantom
