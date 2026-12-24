"""Which PREVIOUS run directories a run may read — the one predicate both enforcers of the
run-history depth read: the action gate (`read_gate`) and the jail's mounts (`readable`).

The depth is the operator's setting (`capabilities.runs`: none | last | all). Landlock has no
deny rule, so the jail enforces it by NOT mounting the routine dir readable: the dir is
list-only, its children are mounted one by one, and under `runs/` only the permitted run dirs
are. Run ids therefore stay enumerable while contents are refused; a granted root containing
the routine dir is one hierarchy the depth cannot bind inside, which `note` reports.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .capabilities import RUN_HISTORY_LEVELS

RUNS_DIR = "runs"


@dataclass(frozen=True)
class Scope:
    """The run-history facts one jail composition needs. `root` is the ROUTINE's own
    directory, never a child run's workspace; `current` is the ROOT run directory's name,
    whose tree stays readable at every depth.
    """

    root: Path
    depth: str = "last"
    current: str = ""


def _routine_root(ctx: Any) -> Path:
    # deferred: the engine imports this package
    from rsched.engine.files.reach import routine_root

    return routine_root(ctx).resolve()


def scope_for_ctx(ctx: Any) -> Scope | None:
    """The scope of one LIVE run, or None when the context carries no grants to read a depth
    from, or is not a full live run. Total, because a jail composition that raises costs the
    run every util; with no scope the action gate still refuses the path.
    """
    grants = ctx.grants
    if grants is None:
        return None
    depth = getattr(grants, "run_history", "none")
    try:
        root = _routine_root(ctx)
        current = ctx.root_run_dir.name
    except (AttributeError, OSError):
        return None
    return Scope(root=root, depth=depth if depth in RUN_HISTORY_LEVELS else "none",
                 current=current)


def default_scope(own_dir: Path) -> Scope:
    """The scope for a jail whose policy carries a routine dir but NO run to read a depth
    from — an admission jail, composed before a run exists. It fails closed at `last`, the
    floor every routine's own policy carries: a jail built on a guess guesses narrow.
    """
    return Scope(root=Path(own_dir).resolve(), depth="last")


def runs_dir(scope: Scope) -> Path:
    """The tree the depth governs: the ROUTINE's `runs/`, resolved."""
    return (scope.root / RUNS_DIR).resolve()


def _names(scope: Scope) -> list[str]:
    """Every run directory name under `runs/`, sorted — timestamps, so chronological. Empty
    for a `runs/` that does not exist or cannot be listed.
    """
    try:
        return sorted(d.name for d in runs_dir(scope).iterdir() if d.is_dir())
    except OSError:
        return []


def last_prior(runs: Path, current: str) -> str | None:
    """The newest run directory under `runs` that is not `current` — what the `last` depth
    means, for the action gate and the jail alike.
    """
    try:
        prior = sorted(d.name for d in runs.iterdir() if d.is_dir() and d.name != current)
    except OSError:
        return None
    return prior[-1] if prior else None


def readable(scope: Scope) -> list[Path]:
    """The PRIOR run directories this depth may read — one read-only jail rule each. Empty at
    `none`. The current run's own tree is not here: `current_dir` carries it.
    """
    if scope.depth == "all":
        names = [n for n in _names(scope) if n != scope.current]
    elif scope.depth == "last":
        last = last_prior(runs_dir(scope), scope.current)
        names = [last] if last else []
    else:
        names = []
    return [runs_dir(scope) / n for n in names]


def current_dir(scope: Scope) -> Path | None:
    """The current ROOT run's directory, when it exists — readable at every depth: it holds
    the run's status, its archived history and every child run's workspace.
    """
    if not scope.current:
        return None
    d = runs_dir(scope) / scope.current
    return d if d.exists() else None


def refused(scope: Scope) -> list[str]:
    """The run directory names this depth withholds."""
    allowed = {p.name for p in readable(scope)} | {scope.current}
    return [n for n in _names(scope) if n not in allowed]


def uncarvable(scope: Scope, roots: tuple[Path, ...]) -> list[str]:
    """Granted roots that CONTAIN the governed `runs/`, so the depth cannot bind inside them:
    a root is mounted as one hierarchy. Reported, never carved.
    """
    governed = runs_dir(scope)
    out = []
    for root in roots:
        resolved = Path(root).resolve()
        if governed.is_relative_to(resolved) and resolved != governed:
            out.append(str(resolved))
    return sorted(set(out))


def read_gate(ctx: Any, resolved: Path) -> str | None:
    """The action layer's refusal for a previous-run path, or None when the read is allowed.
    It judges the RESOLVED path against the routine's `runs/` — a child reaches that tree
    through its parent's — and never refuses the current run's own tree.
    """
    g = ctx.grants
    if g is None:
        return None
    runs = (_routine_root(ctx) / RUNS_DIR).resolve()
    try:
        rel = resolved.relative_to(runs)
    except ValueError:
        return None
    if resolved.is_relative_to(ctx.root_run_dir.resolve()):
        return None
    if g.run_history == "none":
        # only a scope without history gets here (a child run), so the wording must not
        # claim the ROUTINE lacks a permission
        return ("previous runs are not readable in this scope — a routine reads its own "
                "last run by default, but sub-workflows run without run history; fold "
                "what the child needs into its brief instead")
    if g.run_history == "last":
        last = last_prior(runs, ctx.root_run_dir.name)
        if not rel.parts or rel.parts[0] != last:
            return (f"previous runs are readable at the default 'last' depth only "
                    f"({'runs/' + last if last else 'none exists yet'}); the routine's "
                    f"run-history setting at 'all' opens them for longitudinal work — the "
                    f"operator's choice")
    return None


def note(scope: Scope | None, roots: tuple[Path, ...] = ()) -> dict:
    """The observation field naming what the jail withheld from THIS call — {} when the depth
    refuses nothing. A util handed a deeper path meets a bare kernel permission error, so the
    engine says why instead.
    """
    if scope is None or not (held := refused(scope)):
        return {}
    open_roots = uncarvable(scope, roots)
    text = (
        f"this routine's run-history depth is '{scope.depth}', so the jail mounts only the run "
        f"directories that depth allows: a util, script or shell command handed a path under "
        f"runs/ outside them cannot open it, and meets a kernel permission error rather than a "
        f"readable refusal (Landlock has no deny rule, so the depth is enforced by mounting "
        f"the permitted run dirs and nothing else — the names stay listable, the contents do "
        f"not). The current run's own tree is always readable. The depth is the operator's "
        f"setting (`capabilities.runs`: none | last | all) — if longitudinal work genuinely "
        f"needs the archive, ask for 'all' with a deferred ask_user instead of reaching around "
        f"it.")
    if open_roots:
        text += (f" NOTE: the granted root(s) {', '.join(open_roots)} contain this routine's "
                 f"directory, and a root is mounted as one hierarchy — inside them the depth "
                 f"does NOT bind.")
    out: dict = {"run_depth": {
        "depth": scope.depth,
        "readable_runs": sorted({*(p.name for p in readable(scope)), scope.current}),
        "refused_runs": len(held),
        "note": text}}
    if open_roots:
        out["run_depth"]["not_enforced_under"] = open_roots
    return out
