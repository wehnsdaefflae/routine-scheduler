"""Judging a util's header at save time: `header_problems` is the gate `write_util` passes —
an over-tolerant reading here admits a util nobody can audit — and `widening` names what a
revision lets the util reach that it could not before. The header is not trusted alone: the
SOURCE is read for credential-shaped env vars and sibling calls the header does not declare,
because only a declared secret is injected and only a declared call is resolved.
"""

from __future__ import annotations

import re

from rsched.core.ids import is_slug

from . import ingests
from .header import GU_CALL_RE, line_value, parse_fs, parse_header
from .verbs import declared_verbs

# Three shapes of reading a credential from the environment are recognised:
#   direct    — os.environ["NAME"] / os.environ.get("NAME") / os.getenv("NAME")
#   indirect  — VAR = "NAME"  then  os.environ[VAR] / os.getenv(VAR): a module-level string
#               constant is resolved to the name it holds
#   grouped   — KEYS = ("A_PASS", "B_TOKEN", …)  then  for k in KEYS: os.environ.get(k): when
#               the env key is a variable no single constant explains, every credential-shaped
#               name grouped in a module-level tuple or list counts as read
_ENV_READ = r"""os\.(?:environ(?:\.get\(|\[)|getenv\()\s*"""
_SECRETISH = re.compile(_ENV_READ + r"""["']([A-Z][A-Z0-9_]*)["']""")
_ENV_VAR_KEY = re.compile(_ENV_READ + r"""([A-Za-z_][A-Za-z0-9_]*)\b""")
_CONST_ASSIGN = re.compile(r"""^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["']([A-Z][A-Z0-9_]*)["']""",
                           re.MULTILINE)
_GROUP_ASSIGN = re.compile(r"""^\s*[A-Za-z_][A-Za-z0-9_]*\s*=\s*[(\[]([^)\]]*)[)\]]""",
                           re.MULTILINE)
_LITERAL = re.compile(r"""["']([A-Z][A-Z0-9_]*)["']""")
#: An env-var name that smells like a credential.
_SECRET_HINT = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS|CREDENTIAL)S?$")


def _secrets_read(content: str) -> set[str]:
    """The credential-shaped env var NAMES the code reads, in any of the three shapes above."""
    used = {v for v in _SECRETISH.findall(content) if _SECRET_HINT.search(v)}
    consts = dict(_CONST_ASSIGN.findall(content))
    var_keys = _ENV_VAR_KEY.findall(content)
    for var in var_keys:
        literal = consts.get(var)
        if literal and _SECRET_HINT.search(literal):
            used.add(literal)
    if any(var not in consts for var in var_keys):
        for group in _GROUP_ASSIGN.findall(content):
            used |= {lit for lit in _LITERAL.findall(group) if _SECRET_HINT.search(lit)}
    return used


def undeclared_secrets(content: str) -> list[str]:
    """Credential-looking env vars the code reads but its `secrets:` line does not declare."""
    declared = {s.upper() for s in parse_header(content)["secrets"]}
    return sorted(_secrets_read(content) - declared)


def header_problems(content: str) -> list[str]:
    """What keeps a util's source from being saved; [] when its header is honest.

    The header must carry a summary, a `usage:` block naming at least one invocation, at least
    one tag, a `net:` and an `fs:` declaration, a `secrets:` line covering every
    credential-looking env var the code reads (bound only to verbs the usage block lists), a
    `calls:` line of slugs covering every sibling the code execs, and a well-formed
    `ingests:` line when it has one. A `# secrets:` comment above the docstring is invisible
    to the parser, which is exactly the failure this gate stops.
    """
    h = parse_header(content)
    problems = []
    if not h["summary"]:
        problems.append("no module docstring — the first line must be '<name> — <summary>'")
    usage_lines = h["usage"].splitlines()
    if not h["usage"]:
        problems.append("docstring needs a 'usage: gu <name> …' line")
    elif len(usage_lines) == 1 and not usage_lines[0].split(":", 1)[1].strip():
        problems.append("the 'usage:' label names no invocation — put the call form on that "
                        "line, or list one per verb on the lines directly under it (that whole "
                        "block is what a caller is shown before it calls this util)")
    if not h["tags"]:
        problems.append("docstring needs a 'tags: <tag>, <tag>, …' line (at least one tag)")
    if h["net"] not in ("outbound", "none"):
        problems.append("docstring needs a 'net: outbound' or 'net: none' line — declare "
                        "whether this util opens network connections; the sandbox denies "
                        "all TCP to a util declaring none (or declaring nothing)")
    if not h["fs"]:
        problems.append("docstring needs an 'fs:' line — declare what filesystem this util "
                        "needs: 'none', 'roots' (the run's granted roots, for a util that "
                        "acts on caller-supplied paths), or 'rw <path>' / 'ro <path>' for a "
                        "private store. Undeclared is treated as none, and the declaration "
                        "only ever narrows what the run already granted")
    else:
        problems += parse_fs(h["fs"])[2]
    # A `NAME@verb` scope is only enforceable against the verb vocabulary the util's own
    # `usage:` block declares: a binding to an unlisted verb would withhold the secret on
    # every call and look exactly like a credential nobody provisioned.
    vocabulary = set(declared_verbs(content))
    unknown = sorted({f"{s}@{v}" for s, verbs in h["verb_secrets"].items()
                      for v in verbs if v not in vocabulary})
    if unknown:
        problems.append("the 'secrets:' line binds a secret to a verb the 'usage:' block does "
                        f"not list: {', '.join(unknown)} — the sandbox reads that block as the "
                        "verb vocabulary, so a secret bound to an unlisted verb is withheld on "
                        f"every call. Known verbs: {', '.join(sorted(vocabulary)) or '(none)'}")
    undeclared = undeclared_secrets(content)
    if undeclared:
        problems.append("code reads credential env var(s) not declared in the docstring's "
                        f"'secrets:' line: {', '.join(undeclared)} — declare them there "
                        "(the Settings page only prompts for declared secrets, and the "
                        "sandbox injects only declared ones)")
    # `parse_header` drops a `calls:` entry that is not a slug, so prose on that line would
    # ride along invisibly — and be a silent miss the day one of its words IS a util name.
    calls_value = (line_value(h["doc"], "calls") or "").strip()
    junk = [tok for tok in (t.strip() for t in calls_value.split(","))
            if tok and tok.lower() not in ("(none)", "none") and not is_slug(tok)]
    if junk:
        problems.append("the docstring's 'calls:' line must name util slugs, comma-separated "
                        f"(or 'none'): {', '.join(repr(j) for j in junk)} is not a slug — the "
                        "sandbox resolves secrets, net and fs over this line, so anything it "
                        "cannot parse is silently ignored")
    declared_calls = set(h["calls"])
    undeclared_calls = sorted({c for c in GU_CALL_RE.findall(content)
                               if c not in declared_calls})
    if undeclared_calls:
        problems.append("code execs sibling util(s) not declared on the docstring's "
                        f"'calls:' line: {', '.join(undeclared_calls)} — declare them "
                        "(the sandbox resolves secrets and net access transitively over "
                        "declared calls; an undeclared sibling runs without its needs)")
    return problems + ingests.problems(h["doc"])


def widening(old_src: str, new_src: str) -> list[str]:
    """What a revision lets the util reach that it could not before — new secrets, a secret
    on more verbs, network where there was none, new callees, new filesystem reach — as
    short phrases; [] when it reaches nothing new. A revision that widens is a new grant in
    the shape of a bug fix, so it is asked about whatever the routine's approval setting says.
    """
    old, new = parse_header(old_src), parse_header(new_src)
    out = [f"the secret {s}" for s in new["secrets"] if s not in old["secrets"]]
    # unbinding a verb-scoped secret hands it to every verb's callers
    for secret, verbs in old["verb_secrets"].items():
        if secret not in new["secrets"]:
            continue
        now = new["verb_secrets"].get(secret, set())
        if not now:
            out.append(f"the secret {secret} on every verb (was only {', '.join(sorted(verbs))})")
        elif now - verbs:
            out.append(f"the secret {secret} on the verb {', '.join(sorted(now - verbs))}")
    if new["net"] == "outbound" and old["net"] != "outbound":
        out.append("the network")
    out += [f"the util {c}" for c in new["calls"] if c not in old["calls"]]
    if new["fs_roots"] and not old["fs_roots"]:
        out.append("the routine's folders")
    had = set(old["fs_paths"])
    for mode, path in new["fs_paths"]:
        if (mode, path) not in had and ("rw", path) not in had:
            out.append(f"{'writing' if mode == 'rw' else 'reading'} {path}")
    return out
