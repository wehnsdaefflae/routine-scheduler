"""The gate-check VOCABULARY: what each kind of check asks, its parameters, whether a check
list is sound, and what jail it needs.

A gate is a list of checks in routine.yaml (`run_gate.checks`), each a known question with
parameters. Every check obeys one rule: it answers "no work" only when it KNOWS there is none;
whatever it cannot establish is work, unless that one check declares `on_unknown: skip`. This
half is imported by the daemon, the config loader and the console. The checks themselves are
answered by `kit/`, inside the jail, and the two halves never import each other.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple


class Param(NamedTuple):
    """One parameter of a check kind: its type (a key of `_TYPES`), whether the kind needs it,
    and the help line the console's form shows.
    """

    typ: str
    required: bool
    doc: str


class Kind(NamedTuple):
    """One kind of check: the question it answers, in a line, and its own parameters."""

    meaning: str
    params: dict[str, Param]


#: The check vocabulary. The console renders its forms from this table, a run reads it as the
#: list of checks it may write, and `validate` checks a routine.yaml against it, so a kind
#: cannot be half-added. `kit/run.py` holds the function answering each kind but `script`.
KINDS: dict[str, Kind] = {
    "mail": Kind(
        "mail waits in a mailbox — unread, or new since the last run that finished ok",
        {"host": Param("str", True, "IMAP server, e.g. imap.example.org or imap.gmail.com"),
         "port": Param("int", False, "IMAP port (default 993)"),
         "mode": Param("str", False,
                       ("`unseen` (default): any unread message; `new`: any message "
                        "that arrived after the last ok run started")),
         "user_secret": Param("secret", False, "secret holding the login name"),
         "password_secret": Param("secret", False, "secret holding the password"),
         "accounts_secret": Param(
             "secret", False,
             ("secret holding a JSON account map {name: {email, app_password}} "
              "— used instead of user_secret/password_secret")),
         "account": Param("str", False, "which account of accounts_secret (default: the first)"),
         "folders": Param("list", False,
                          ("folders to look in (default INBOX); a special-use "
                           "flag such as \\All or \\Sent names the folder whatever "
                           "the server calls it")),
         "senders_file": Param(
             "path", False,
             ("a JSON file in the routine's own directory with `senders` and/or "
              "`sender_domains` lists — mail FROM those counts")),
         "from_any": Param("list", False, "mail whose From contains one of these counts"),
         "subject_any": Param("list", False,
                              ("mail whose Subject contains one of these counts — "
                               "with the two above a WATCH LIST: a message counts "
                               "when it meets any of them (none given: every "
                               "message counts)")),
         "from_domains_not": Param(
             "list", False, "never count mail from these domains (and their subdomains)")}),
    "url_changed": Kind(
        "a web page, feed or API answers differently than it did at the last ok run",
        {"url": Param("str", True, "the address to fetch (GET)"),
         "select": Param("str", False,
                         ("what to compare: `body` (default), `feed` (the set of "
                          "RSS/Atom item ids), or `json:<dotted.path>` where `*` maps "
                          "over a list (e.g. json:data.*.id)")),
         "token_secret": Param("secret", False,
                               "secret holding a bearer token for the request"),
         "auth_source": Param("str", False,
                              "an entry of the web-auth secret to log in with (Basic)"),
         "auth_secret": Param("secret", False,
                              "the web-auth secret (default WEB_AUTH_SOURCES)")}),
    "files_changed": Kind(
        "a file under a folder is new or changed since the last ok run",
        {"paths": Param("list", True,
                        ("folders (inside the routine's filesystem roots or its own "
                         "directory) to look in")),
         "glob": Param("str", False, "only files matching this pattern (default: every file)"),
         "nonempty": Param("bool", False,
                           ("report work whenever the folder itself holds ANY matching "
                            "file (for an intake folder the routine empties; subfolders "
                            "such as an archive are not looked in — ask for them with a "
                            "`**` glob)"))}),
    "unpaired_files": Kind(
        "a source file still has no output beside it (a work queue defined by files)",
        {"path": Param("path", True, "the folder holding sources and outputs"),
         "match": Param("str", True, "which files are sources, e.g. *.mp4"),
         "output": Param("str", True,
                         ("the output name for a source, with {stem} and {suffix}, "
                          "e.g. `{stem} [done]{suffix}`")),
         "exclude": Param("list", False,
                          ("patterns that are never sources, e.g. tmp*.mp4 (an "
                           "output is recognised by its name without being listed)"))}),
    "repo_changed": Kind(
        "a git repository has new commits since the last ok run",
        {"path": Param("path", True, "the repository (inside the routine's roots)"),
         "ref": Param("str", False, "branch or ref to watch (default HEAD)")}),
    "runs_since": Kind(
        "other routines have run since the last ok run (for routines that review runs)",
        {"min_runs": Param("int", False, "how many new runs count as work (default 1)"),
         "routines": Param("list", False,
                           ("only these routines (default: every routine but this "
                            "one)"))}),
    "state": Kind(
        "a file in the routine's own directory says work is waiting",
        {"file": Param("path", True, "a path relative to the routine's directory"),
         "key": Param("str", False,
                      ("a dotted path inside the JSON file (without it: the file is "
                       "work when it exists and is not empty)")),
         "idle_values": Param("list", False,
                              ("the value at `key` means NO work only when it is one "
                               "of these — any other value is work (e.g. a phase)")),
         "missing_field": Param("str", False,
                                ("the value at `key` (the whole file when no key) "
                                 "is a list: work when any item lacks this field "
                                 "(e.g. an untested candidate)"))}),
    "dates": Kind(
        "a dated duty is due",
        {"from": Param("str", False, "work every fire from this date on (YYYY-MM-DD)"),
         "until": Param("str", False, "…until this date, inclusive (with `from`: a window)"),
         "file": Param("path", False, "a JSON file in the routine's directory holding dates"),
         "key": Param("str", False,
                      ("a dotted path to a date or a list of dates in that file "
                       "(`*` maps over a list, e.g. obligations.*.due_date)")),
         "within_days": Param("int", False,
                              "a file date counts this many days early (default 0)"),
         "done_key": Param("str", False,
                           ("the field of each listed item saying it is finished "
                            "(e.g. status) — needs a key <list>.*.<date field>")),
         "done_values": Param("list", False,
                              ("the values of done_key that mean finished — such "
                               "an item's date is never due"))}),
    "weekdays": Kind(
        "a standing duty is due on these weekdays",
        {"days": Param("list", True,
                       ("weekday numbers, 0 = Monday … 6 = Sunday — the first fire on "
                        "such a day is work"))}),
    "max_quiet": Kind(
        "the last ok run is older than this — a backstop every gate should carry",
        {"days": Param("int", True, "at most this many days between ok runs")}),
    "script": Kind(
        "the routine's own custom predicate, scripts/admit.py",
        {}),
}

#: What a value of each parameter type must be.
_TYPES: dict[str, Callable[[object], bool]] = {
    "str": lambda v: isinstance(v, str),
    "secret": lambda v: isinstance(v, str),
    "path": lambda v: isinstance(v, str),
    "int": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "list": lambda v: isinstance(v, list),
}

#: The kinds that need the network and the parameters whose values name secrets. The jail is
#: built from these, so a check can never reach further than its kind needs.
NET_KINDS = frozenset({"mail", "url_changed"})
SECRET_PARAMS = frozenset(name for kind in KINDS.values()
                          for name, param in kind.params.items() if param.typ == "secret")
DEFAULT_AUTH_SECRET = "WEB_AUTH_SOURCES"   # noqa: S105 — the secret's NAME, never its value

#: Keys every check may carry beside its kind's own parameters: its id, the JOB it watches —
#: a check that finds work makes that job due, one naming no job makes every job due; the
#: engine reads it from gate.json, the kit never does — and its fail policy, `on_unknown`.
COMMON_KEYS = ("kind", "id", "job", "on_unknown")

#: What a check that CANNOT BE READ answers. `run` is the rule and the default: a wrong "run"
#: costs one ordinary fire, a wrong "skip" silently loses work. A routine may set `skip` on
#: ONE named check whose unreadability is itself uninteresting; the reason still names what
#: could not be checked. Never a per-instance default.
ON_UNKNOWN = ("run", "skip")
DEFAULT_ON_UNKNOWN = "run"


def _is_job_id(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]*", value))


def validate(checks: object) -> list[str]:
    """Problems with a `run_gate.checks` list, as sentences — empty when it is sound.

    Structural only: whether a named secret is granted, or a path lies inside the routine's
    roots, is judged at preparation, which alone holds the grants.
    """
    if checks is None:
        return []
    if not isinstance(checks, list):
        return ["run_gate.checks must be a list"]
    problems: list[str] = []
    seen: set[str] = set()
    for i, check in enumerate(checks):
        where = f"run_gate.checks[{i}]"
        if not isinstance(check, dict):
            problems.append(f"{where} must be a mapping")
            continue
        kind = check.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            problems.append(f"{where}: unknown kind {kind!r} (one of {', '.join(KINDS)})")
            continue
        cid = str(check.get("id") or f"c{i + 1}")
        if cid in seen:
            problems.append(f"{where}: duplicate id {cid!r}")
        seen.add(cid)
        params = KINDS[kind].params
        problems.extend(f"{where}: {kind} takes no parameter {name!r}"
                        for name in check if name not in COMMON_KEYS and name not in params)
        for name, param in params.items():
            value = check.get(name)
            if value in (None, "", []):
                if param.required:
                    problems.append(f"{where}: {kind} needs {name!r}")
            elif not _TYPES[param.typ](value):
                problems.append(f"{where}: {name} must be a {param.typ}")
        problems.extend(_kind_problems(where, kind, check))
    return problems


def _kind_problems(where: str, kind: str, check: dict) -> list[str]:
    """What the parameter table cannot say: each kind's own rules, and the common keys'."""
    out: list[str] = []
    if kind == "mail":
        pair = bool(check.get("user_secret")) and bool(check.get("password_secret"))
        if not pair and not check.get("accounts_secret"):
            out.append(f"{where}: mail needs user_secret + password_secret, or accounts_secret")
        if check.get("mode") not in (None, "unseen", "new"):
            out.append(f"{where}: mail.mode is unseen or new")
    days = check.get("days") or []
    if kind == "weekdays" and not (isinstance(days, list)
                                   and all(isinstance(d, int) and 0 <= d <= 6 for d in days)):
        out.append(f"{where}: weekdays.days are numbers 0 (Monday) to 6 (Sunday)")
    if kind == "max_quiet" and isinstance(check.get("days"), int) and check["days"] < 1:
        out.append(f"{where}: max_quiet.days must be at least 1")
    if "on_unknown" in check and check["on_unknown"] not in ON_UNKNOWN:
        out.append(f"{where}: on_unknown is {' or '.join(ON_UNKNOWN)} — what this check "
                   f"answers when it cannot be READ (default {DEFAULT_ON_UNKNOWN})")
    named = "job" in check
    if named and not _is_job_id(check["job"]):
        out.append(f"{where}: job is the kebab-case id of the job this check watches")
    elif kind in ("max_quiet", "script") and named:
        # How long a JOB may rest is its own clock (`quiet_days`): the last ok run is the
        # routine's, so a max_quiet tagged to one job would never measure it.
        out.append(f"{where}: {kind} watches the routine, not one job — give the job "
                   "quiet_days instead")
    if kind == "url_changed":
        sel = str(check.get("select") or "body")
        if sel not in ("body", "feed") and not sel.startswith("json:"):
            out.append(f"{where}: url_changed.select is body, feed or json:<dotted.path>")
    if kind in ("state", "dates") and str(check.get("file") or "").startswith("/"):
        out.append(f"{where}: {kind}.file is relative to the routine's directory")
    if kind == "dates" and not (check.get("from") or check.get("file")):
        out.append(f"{where}: dates needs `from` (a window) or `file` (dates the run keeps)")
    if kind == "dates" and check.get("done_key") and "*." not in str(check.get("key") or ""):
        out.append(f"{where}: dates.done_key needs a key of the form <list>.*.<date field>")
    if kind == "dates" and isinstance(check.get("within_days"), int) and check["within_days"] < 0:
        # A lead time counts a date EARLY; a negative one would read a due duty as not due.
        out.append(f"{where}: dates.within_days is 0 or more (days early a date counts)")
    if kind == "unpaired_files" and "{stem}" not in str(check.get("output") or ""):
        out.append(f"{where}: unpaired_files.output must contain {{stem}}")
    return out


def secrets_named(checks: list[dict]) -> set[str]:
    """Every secret a check list names — what preparation must be allowed to inject."""
    named = {str(c[p]) for c in checks for p in SECRET_PARAMS if c.get(p)}
    for c in checks:
        if c.get("auth_source") and not c.get("auth_secret"):
            named.add(DEFAULT_AUTH_SECRET)
    return named


def needs_net(checks: list[dict]) -> bool:
    """True when a check asks a server: only then is the checks' jail given the network."""
    return any(c.get("kind") in NET_KINDS for c in checks)


def _raw_paths(check: dict) -> list[str]:
    """The folder parameters of one check, as written — the only kinds that walk a folder."""
    kind = check.get("kind")
    raws = ([*(check.get("paths") or [])] if kind == "files_changed" else
            [check.get("path")] if kind in ("repo_changed", "unpaired_files") else [])
    return [str(raw) for raw in raws if raw]


def _resolve(raw: str, routine_dir: Path) -> Path:
    path = Path(raw).expanduser()
    return path if path.is_absolute() else routine_dir / path


def paths_named(checks: list[dict], routine_dir: Path) -> list[Path]:
    """The folders and repositories a check list reads, as absolute paths (a relative one is
    under the routine's directory). Each must lie inside a granted root, which preparation
    verifies before it mounts anything.
    """
    return [_resolve(raw, routine_dir) for c in checks for raw in _raw_paths(c)]


def folder_problems(checks: list[dict], routine_dir: Path) -> list[str]:
    """Path parameters that name a FILE, as sentences — the one thing about a check list that
    needs the filesystem, so it is apart from `validate`, which is structural.

    A folder check configured with a file is unanswerable FOREVER: every ask raises, unknown
    counts as work, and the fire is admitted by ignorance — invisibly, on any day the gate's
    other reasons would have admitted it anyway. Said once, where the author is looking, it
    costs one line; left to the fires it is never said to anybody.

    A path that is MISSING is not a problem here. A folder a routine has not created yet is a
    legitimate configuration — the first fire makes it, or the check answers "no work" until
    something does. A regular file is the one case that can never become a folder on its own.
    """
    # `validate` runs first at both doors — the CLI reads a parsed RunGateConfig, `judge`
    # refuses a non-object entry of its own — so every entry here is a check.
    out: list[str] = []
    for i, check in enumerate(checks):
        cid = str(check.get("id") or f"c{i + 1}")
        kind = str(check.get("kind"))
        out.extend(
            f"check {cid} ({kind}) watches {path}, which is a FILE — this kind walks a "
            f"FOLDER, so the check can never be answered and every fire is admitted by "
            f"ignorance; name the folder holding it, narrowing with a glob if you mean "
            f"that one file"
            for raw in _raw_paths(check) if (path := _resolve(raw, routine_dir)).is_file())
    return out
