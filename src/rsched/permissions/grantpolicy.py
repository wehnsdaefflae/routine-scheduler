"""`GrantPolicy` — what one run may DO, and the one object every gate asks.

It answers from the routine's OWN capabilities plus the run's one-time grant overlay, never
from a permission doc: a doc held without its capability fails CLOSED, which is why the two
layers are separate. Frozen, because no run writes its own config: the web layer writes a
forever-decision to routine.yaml and the engine folds a now-decision in with `with_overlay`.
Every refusal it words ends in the way out (`request_route`).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from rsched.sandbox import sealtable
from rsched.utils import utils_lib

from . import utilgate
from .capabilities import (
    CONFIG_FILE,
    DEFAULT_KIND_SOURCE,
    GATED_KINDS,
    RECIPE_PREFIXES,
    REMINDER_LEVELS,
    RUN_HISTORY_LEVELS,
    effective_settings,
    normalize_capabilities,
    split_util_verb,
)
from .declarations import read_library_requires

_RUNS_RANK = {level: n for n, level in enumerate(RUN_HISTORY_LEVELS)}
_REMINDER_RANK = {level: n for n, level in enumerate(REMINDER_LEVELS)}
_READ_KINDS = ("read_file", "view_image")
_WRITE_KINDS = ("write_file", "edit_file")

#: The words every denial of an UNDECIDED entity ends with (`GrantPolicy.request_route`). A
#: constant because the `capability-denied` assist predicate recognises a refusal the run
#: could still ask for by exactly this phrase.
REQUEST_ROUTE_MARK = "request it: ask_user with request:"


def _norm_rel(path: str) -> str:
    p = str(path or "").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def is_recipe_path(path: str) -> bool:
    """Is `path` (relative to the routine dir) part of the routine's RECIPE? An open job's own
    recipe is: `jobs/<id>/main.md` and its `stages/` are the operator's instructions for that
    job, sealed on the routine's terms — as under `tasks/<id>/`, the other workspace root.
    """
    p = _norm_rel(path)
    parts = p.split("/")
    if len(parts) >= 3 and parts[0] in ("jobs", "tasks"):   # <ws>/<id>/<the job's own recipe>
        p = "/".join(parts[2:])
        return p in {"main.md", "stages"} or p.startswith("stages/")
    return any(p == pre.rstrip("/") or p.startswith(pre) for pre in RECIPE_PREFIXES)


def is_runs_path(path: str) -> bool:
    """Is `path` (relative to the routine dir) under runs/, the engine's own tree?"""
    p = _norm_rel(path)
    return p == sealtable.RUNS.name or p.startswith(f"{sealtable.RUNS.name}/")


def _asks(level: str, creating: bool) -> bool:
    """Does an approval dial at `level` ask the user for this write?"""
    return level == "always" or (level == "creations" and creating)


@dataclass(frozen=True)
class GrantPolicy:
    """One run's enforcement view: the routine's enabled capabilities, the decisions made
    about its entities, and which library docs cover each capability — so a denial can name
    the permission whose conduct prose the user would activate alongside it.
    """

    active: tuple[str, ...] = ()               # held conduct-permission slugs (prompt prose)
    actions: frozenset = frozenset()           # enabled gated action kinds
    utils: frozenset = frozenset()             # enabled reserved utils (`name` or `name:verb`)
    gated_utils: dict = field(default_factory=dict)   # util → library docs reserving ALL of it
    #: util → {verb: docs} for a util reserved only VERB BY VERB; its other verbs stay open.
    gated_verbs: dict = field(default_factory=dict)
    kind_sources: dict = field(default_factory=dict)  # gated kind → library docs requiring it
    confirm: str = "always"                    # write_util approval dial
    rule_confirm: str = "always"               # write_rule approval dial
    remind_confirm: str = "always"             # curated-reminder approval dial
    run_history: str = "none"                  # previous-runs read access: none | last | all
    reminders: str = "none"                    # the reminder layer: none | local | global
    jobs: str = "off"                          # the job layer: off | on
    #: Entity ids the user denied FOREVER (routine.yaml `grants:` false rows): never routed to
    #: a request again.
    denied: frozenset = frozenset()
    #: The run's one-time decisions (`with_overlay`), so every consumer reads ONE policy.
    granted_now: frozenset = frozenset()
    denied_now: frozenset = frozenset()
    #: Is the routine's own RECIPE writable — the `write_recipe` capability, or a revise leg.
    #: routine.yaml never is.
    recipe_unlocked: bool = False
    #: An admin conversation leg (`admin.py`): CAPABILITY gating is lifted, the structural and
    #: ownership gates are not. Never persisted, never inherited by a child run.
    admin: bool = False
    #: The live run's ts: `runs/<current_run_ts>/` is the run's OWN tree and stays readable
    #: at every run-history depth.
    current_run_ts: str = ""
    #: A child run. Children run with capabilities OFF whatever the parent holds; this only
    #: reshapes denial WORDING, so a child is never told the routine lacks what it holds.
    is_subrun: bool = False
    #: The util library root, for the reserved-util gate's `calls:` tree and write_util's
    #: create-or-revise split. None skips the tree and reads every write_util as a creation.
    libraries_home: Path | None = None

    def allows_kind(self, kind: str) -> bool:
        if kind == "job":
            # the SETTING decides, for an admin leg too: without it there is no job store
            return self.jobs_on
        if kind == "goal":
            # STRUCTURAL: a goal is what a PERSON asked, and only its parent speaks to a child
            return not self.is_subrun
        if self.admin or kind not in GATED_KINDS:
            return True
        if kind == "write_util":
            # either half offers the kind: the model emits write_util for create and revise
            # alike, and `deny` decides which one a call is once the name is known
            return bool({"write_util", "revise_util"} & set(self.actions))
        return kind in self.actions

    def with_overlay(self, granted_now: set[str], denied_now: set[str]) -> GrantPolicy:
        """This policy plus the run's one-time decisions. A granted capability entity is folded
        into the enforced sets, so every gate and the prompt see it; a resource entity rides
        in `granted_now` for its own consumers. Applied over the config-derived policy, never
        stacked.
        """
        actions, utils = set(self.actions), set(self.utils)
        run_history, reminders = self.run_history, self.reminders
        for eid in granted_now:
            cls, _, name = eid.partition(":")
            if cls == "action":
                actions.add(name)
            elif cls == "util":
                utils.add(name)
            elif cls == "runs" and _RUNS_RANK.get(name, 0) > _RUNS_RANK.get(run_history, 0):
                run_history = name
            elif cls == "reminders" and (_REMINDER_RANK.get(name, 0)
                                         > _REMINDER_RANK.get(reminders, 0)):
                reminders = name
        # a `write_recipe` grant landing mid-leg unlocks the recipe; a held one is never lowered
        return replace(self, actions=frozenset(actions), utils=frozenset(utils),
                       run_history=run_history, reminders=reminders,
                       recipe_unlocked=self.recipe_unlocked or "write_recipe" in actions,
                       granted_now=frozenset(granted_now), denied_now=frozenset(denied_now))

    def entity_state(self, eid: str) -> str:
        """The decision about one entity id: 'denied_forever' | 'denied_now' | 'granted_now' |
        'undecided'. Allowed-forever is already folded into this policy's sets.
        """
        if eid in self.denied:
            return "denied_forever"
        if eid in self.denied_now:
            return "denied_now"
        if eid in self.granted_now:
            return "granted_now"
        return "undecided"

    def request_route(self, eid: str, *, blocking_hint: bool = True) -> str:
        """The way out of a denial, by the entity's decision state: an access request for an
        undecided one, a firm 'do not re-request' for a declined one. The ONE wording every
        denial ends with.
        """
        state = self.entity_state(eid)
        if state == "denied_forever":
            return (f"The user has PERMANENTLY declined {eid} for this routine — do not "
                    f"request it again; work without it and note the limitation in your "
                    f"summary if it matters.")
        if state == "denied_now":
            return (f"The user declined {eid} for THIS RUN — do not re-request it now; "
                    f"work without it.")
        if self.is_subrun:
            # a child cannot file an access request, so the request hint would be a dead end
            return (f"Sub-workflows cannot request access. If {eid} is essential, name it "
                    "in your finish summary so the top-level run can request it.")
        hint = (' with mode "blocking" if you cannot proceed without it (deferred '
                "otherwise)" if blocking_hint else "")
        return (f'If it is essential, {REQUEST_ROUTE_MARK} "{eid}" and a '
                f"question saying what you need it for{hint}. The user decides: allow/deny, "
                f"once or forever.")

    @property
    def reminders_on(self) -> bool:
        """Is the reminder layer active for this run? Off, its side fields are projected out
        of the schema.
        """
        return self.reminders != "none"

    @property
    def jobs_on(self) -> bool:
        """Does this routine keep jobs? Off, the `job` kind is projected out of the schema."""
        return self.jobs == "on"

    def reminder_denial(self, scope: str) -> str | None:
        """Why this run may not WRITE a reminder at that scope — or None when it may. Asked of
        the `remind` field, which rides every action kind.
        """
        if self.admin or _REMINDER_RANK.get(self.reminders, 0) >= _REMINDER_RANK.get(scope, 9):
            return None
        if self.reminders == "none":
            return (f"`remind` is switched OFF in this routine's settings — only the user "
                    f"can switch it on. Record what you learned with `note` or memory_write "
                    f"instead. {self.request_route('reminders:local')}")
        return (f"a GLOBAL reminder holds matching actions in other routines too; "
                f"writing the shared store is the curator's setting — leave it local (the "
                f"honest default until its own tally proves the consequence is general; the "
                f"reviewer of the shared store promotes what earns it), or "
                f"{self.request_route('reminders:global')}")

    def needs_confirm(self, creating: bool) -> bool:
        """Must the user approve this write_util? (`creating=False`: a revision)"""
        return _asks(self.confirm, creating)

    def needs_rule_confirm(self, creating: bool) -> bool:
        """Must the user approve this write_rule? (`creating=False`: a revision)"""
        return _asks(self.rule_confirm, creating)

    def needs_remind_confirm(self, creating: bool) -> bool:
        """Must the user approve this curated-reminder write? (`creating=False`: a revision
        or a deletion)
        """
        return _asks(self.remind_confirm, creating)

    def deny(self, action: dict) -> str | None:
        """A precise, actionable refusal of a gated call — or None when it is permitted.
        Worded for the model inside the schema-retry cycle.
        """
        kind = action.get("kind")
        # write_util is ONE kind and two permissions: which capability a call needs depends
        # on whether its target exists, so that is resolved first and gated like any other
        need, mode = kind, ""
        if kind == "write_util":
            name = str(action.get("name") or "")
            revising = self._util_exists(name)
            need = "revise_util" if revising else "write_util"
            mode = (f"util {name!r} {'already exists' if revising else 'does not exist yet'}, "
                    f"so this is a {'REVISION' if revising else 'CREATION'}. ")
        if need in GATED_KINDS and need not in self.actions and not self.admin:
            return self._kind_denial(need, mode)
        if kind == "job" and not self.jobs_on:
            return ("kind=job is switched OFF in this routine's settings (the job layer) — "
                    "only the user can switch it on. Work through your recipe as it stands.")
        if kind == "util":
            return utilgate.deny_util(self, action)
        if kind in _READ_KINDS or kind in _WRITE_KINDS:
            return self._path_denial(action, writes=kind in _WRITE_KINDS)
        return None

    def _util_exists(self, name: str) -> bool:
        """Is `name` already in the library — is this write_util a REVISION? Asked of the live
        library at the call, unless both halves are held and the answer cannot matter.
        """
        if {"write_util", "revise_util"} <= self.actions or self.libraries_home is None:
            return False
        try:
            return utils_lib.exists(self.libraries_home, name)
        except OSError:      # an unreadable library: a creation, as a missing name would be
            return False

    def _kind_denial(self, kind: str, mode: str) -> str:
        """Why a gated kind this run does not hold is refused, and the way out."""
        if kind == "detach":
            # STRUCTURAL: pointing at a permission would send the run after a switch that
            # does not exist
            return ("kind=detach starts a job that outlives a conversation's REPLY, so it exists "
                    "only in a root conversation — no setting switches it on here. Use spawn or "
                    "subtask for work inside this run.")
        srcs = ", ".join(self.kind_sources.get(kind)
                         or [DEFAULT_KIND_SOURCE.get(kind, "util-authoring")])
        if self.is_subrun:
            return (f"kind={kind} is not available to this child sub-workflow — spawned "
                    f"and subtask children run with capabilities switched off (the "
                    f"{srcs} permission is enforced on the parent run, not inherited). "
                    f"Do the work that needs {kind} in the PARENT run, or return the "
                    f"material it needs in your finish summary so the parent can.")
        return (f"{mode}kind={kind} is switched OFF in this routine's capabilities — "
                f"only the user can switch it on (the {srcs} permission covers its "
                f"conduct). Work with what you have. "
                f"{self.request_route(f'action:{kind}')}")

    def _path_denial(self, action: dict, *, writes: bool) -> str | None:
        """The LEXICAL gate on a file action's relative paths: runs/, routine.yaml and the
        recipe. An early correction on the path as written — the resolved gate is the seal.
        """
        paths = [str(action.get("path") or "")]
        if not writes:
            paths += [str(p) for p in action.get("paths") or []]
        for path in paths:
            if not path:
                continue
            rel = _norm_rel(path)
            own_run = bool(self.current_run_ts) and rel.startswith(
                f"runs/{self.current_run_ts}/")
            if is_runs_path(path) and not own_run:
                if writes:
                    return sealtable.RUNS.refusal
                if self.run_history == "none" and not self.admin:
                    # a routine's own policy floors at "last": only a scope without history
                    # (a child run) gets here
                    return ("previous runs under runs/ are not readable in this "
                            "scope — a routine reads its own last run by default, "
                            "but sub-workflows run on their brief alone. "
                            f"{self.request_route('runs:all')}")
            if writes and rel.split("/")[-1] == CONFIG_FILE:
                return sealtable.CONFIG.worded(path=rel, lexical=True)
            if writes and is_recipe_path(path) and not self.recipe_unlocked:
                return sealtable.recipe_refusal(
                    rel, self.request_route(sealtable.RECIPE_ENTITY))
        return None


def load_policy(permissions_home: Path, active: list[str] | None,
                capabilities: dict | None = None, current_run_ts: str = "",
                recipe_unlocked: bool = False, admin: bool = False,
                grants_map: dict | None = None) -> GrantPolicy:
    """Build a run's policy from the routine's OWN capabilities mapping. The library's
    `requires:` declarations contribute only the reserved-util vocabulary and the
    capability → doc index a denial names; `active` is carried for the prompt's prose and
    unlocks nothing; `grants_map` (routine.yaml `grants:`) contributes its deny-forever rows.
    """
    gated_utils: dict[str, list[str]] = {}
    gated_verbs: dict[str, dict[str, list[str]]] = {}
    kind_sources: dict[str, list[str]] = {}
    for slug, req in read_library_requires(permissions_home).items():
        for kind in req.get("actions") or []:
            if kind in GATED_KINDS:
                kind_sources.setdefault(kind, []).append(slug)
        for util in req.get("utils") or []:
            # a bare name reserves the whole util, `name:verb` that one verb
            name, verb = split_util_verb(util)
            if verb:
                gated_verbs.setdefault(name, {}).setdefault(verb, []).append(slug)
            else:
                gated_utils.setdefault(name, []).append(slug)
    caps, _ = normalize_capabilities(capabilities)
    settings = effective_settings(caps)    # the reading the settings page shows, too
    return GrantPolicy(active=tuple(active or []),
                       # the util library sits beside `<libraries_home>/permissions`
                       libraries_home=Path(permissions_home).parent,
                       actions=frozenset(k for k in caps.get("actions") or []
                                         if k in GATED_KINDS),
                       utils=frozenset(caps.get("utils") or []),
                       gated_utils={k: tuple(v) for k, v in gated_utils.items()},
                       gated_verbs={k: {v: tuple(d) for v, d in verbs.items()}
                                    for k, verbs in gated_verbs.items()
                                    if k not in gated_utils},
                       kind_sources={k: tuple(v) for k, v in kind_sources.items()},
                       confirm=settings["confirm"],
                       rule_confirm=settings["rule_confirm"],
                       remind_confirm=settings["remind_confirm"],
                       reminders=settings["reminders"],
                       jobs=settings["jobs"],
                       # floored at `last` for a routine; the engine drops a child to `none`
                       run_history=settings["runs"],
                       denied=frozenset(k for k, v in (grants_map or {}).items()
                                        if v is False),
                       recipe_unlocked=recipe_unlocked,
                       admin=admin,
                       current_run_ts=current_run_ts)
