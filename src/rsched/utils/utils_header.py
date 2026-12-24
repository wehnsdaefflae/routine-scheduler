"""The util HEADER contract — what a util must declare about itself, and what it may read.

Split out of `utils_lib.py` (F393). This is the authoring contract, not the store: the docstring
header every util carries (summary, usage, calls, tags, secrets, net, fs, ingests,
informational-exits) and the checks that make a header honest. `header_problems` gates
`write_util`, so an over-tolerant reading here silently admits a util nobody can audit.

`usage:` is a BLOCK, not a line: a verb-dispatched util lists one invocation per verb, and the
block is every non-blank line under the `usage:` line up to the next header key. Reading only
the first line is what F505 measured — 65 of 111 live utils list continuation lines, so every
discovery surface taught ONE verb of a multi-verb util and the caller guessed the rest
(code-search 702 usage errors, web-request 157, gmail 66 in one fleet window).

The `secrets:` line is the load-bearing one — it is the ONLY thing that decides which
credentials the subprocess env carries (utils_lib.scoped_env), so `undeclared_secrets` reads
the SOURCE for names the header does not declare rather than trusting the header alone. A
trailing `?` marks a secret as OPTIONAL: withheld silently when the user has not granted it,
because a degraded call beats a stalled run.
"""

from __future__ import annotations

import re

from rsched.core.ids import is_slug

from . import ingests

_SUMMARY_RE = re.compile(r'"""(.+?)"""', re.DOTALL)
#: `["gu", "<sibling>"]` exec sites in util or script code — the one home for this pattern:
#: header_problems flags an undeclared call with it, and the script runner and the util gate
#: (`scripts`, `utilgate`) read a call tree through the same regex, so they can never drift.
GU_CALL_RE = re.compile(r"""\[\s*["']gu["']\s*,\s*["']([a-z0-9][a-z0-9-]*)["']""")

# `fs:` entry grammar — the seventh header line, read by sandbox.wrap the way `net:` is.
#   none              nothing beyond the always-mounted base (own dir, tmp, caches, toolchain)
#   roots             the RUN's granted fs roots — for utils that act on caller-supplied paths
#   rw <path>         one private path, read-write   ($VAR and ~ allowed; resolved daemon-side)
#   ro <path>         one private path, read-only
# Entries are comma-separated and combine (`fs: roots, rw $SIGNAL_SESSION_DIR`). A declaration
# only ever SUBTRACTS: a declared path is mounted solely when the run already holds a grant
# covering it, so a routine that can author utils cannot write itself a wider jail.
_FS_ENTRY_RE = re.compile(r"^(ro|rw)\s+(\S.*)$")

# Where the `usage:` block ends: the next header key, or a blank line. Anything between is an
# invocation form the caller needs (a verb line, its one-line gloss, a wrapped flag list).
_HEADER_KEY_RE = re.compile(r"^(tags|calls|secrets|net|fs|ingests|informational-exits)\s*:",
                            re.IGNORECASE)


def usage_block(doc: str) -> str:
    """The `usage:` line PLUS the lines directly under it, verbatim, joined by newline.

    The block ends at the first blank line or the next header key — so a verb-dispatched util's
    whole invocation table travels as one string, and the continuation lines keep the indentation
    their author used (that indentation is the table). Empty when the docstring has no usage line.
    """
    raw = doc.splitlines()
    start = next((i for i, ln in enumerate(raw) if ln.strip().lower().startswith("usage:")), None)
    if start is None:
        return ""
    block = [raw[start].strip()]
    for line in raw[start + 1:]:
        if not line.strip() or _HEADER_KEY_RE.match(line.strip()):
            break
        block.append(line.rstrip())
    return "\n".join(block)


def parse_fs(value: str) -> tuple[bool, list[tuple[str, str]], list[str]]:
    """`(wants the run's roots?, [(mode, path)], problems)` for an `fs:` line's value.

    Paths are returned VERBATIM — `$VAR` and `~` are resolved at dispatch, daemon-side, never
    from the run's environment (a run that could set the variable could aim the mount).
    """
    roots = False
    paths: list[tuple[str, str]] = []
    problems: list[str] = []
    entries = [e.strip() for e in value.split(",") if e.strip()]
    if not entries:
        return False, [], ["fs: needs at least one entry (none | roots | rw <path> | ro <path>)"]
    for entry in entries:
        low = entry.lower()
        if low in ("none", "(none)"):
            continue
        if low == "roots":
            roots = True
            continue
        m = _FS_ENTRY_RE.match(entry)
        if not m:
            problems.append(f"fs: {entry!r} is not a valid entry — use none, roots, "
                            f"'rw <path>' or 'ro <path>'")
            continue
        mode, path = m.group(1), m.group(2).strip()
        if not (path.startswith(("/", "~", "$"))):
            problems.append(f"fs: {path!r} must be an absolute path, a ~ path, or a $VAR")
            continue
        paths.append((mode, path))
    if len(entries) > 1 and any(e.lower() in ("none", "(none)") for e in entries):
        problems.append("fs: 'none' cannot be combined with other entries")
    return roots, paths, problems


def parse_secret_entries(entries: list[str]) -> tuple[list[str], list[str], dict[str, set[str]]]:
    """One `secrets:` line's entries → `(names, optional names, {name: {verbs}})`.

    The entry grammar, and the ONLY place it is read:
      `NAME`            required, every call sees it
      `NAME?`           OPTIONAL (D51) — withheld silently when not granted
      `NAME@verb`       VERB-SCOPED (R2622) — injected only while that verb runs
      `NAME@verb?`      both; `NAME?@verb` is accepted too, authors write either
    A name may be bound to several verbs by repeating it (`K@a, K@b`), which is how one
    credential serves two verbs without reaching a third.

    `names` carries BARE names in every case, so injection (`utils_run.scoped_env`) and the
    undeclared-read gate (`undeclared_secrets`) are untouched by either marker — a scope
    narrows WHEN a declared secret is injected, never whether it was declared.
    """
    names: list[str] = []
    optional: list[str] = []
    verbs: dict[str, set[str]] = {}
    for raw in entries:
        entry = raw.strip()
        is_optional = entry.endswith("?")
        if is_optional:
            entry = entry[:-1].strip()
        name, _, verb = entry.partition("@")
        name, verb = name.strip(), verb.strip()
        if name.endswith("?"):          # `NAME?@verb` — the marker on the name side
            name, is_optional = name[:-1].strip(), True
        if not name:
            continue
        if name not in names:
            names.append(name)
        if is_optional and name not in optional:
            optional.append(name)
        if verb:
            verbs.setdefault(name, set()).add(verb)
    return names, optional, verbs


def parse_header(src: str) -> dict:
    """The docstring header — the util's ONLY machine-read surface: summary, the usage BLOCK
    (`usage_block`: every invocation form the author listed, not just the first line), tags,
    declared secrets, declared sibling `calls:` (drives transitive secret/net/fs resolution,
    see util_needs), the `net:` declaration ("outbound" | "none"; "" = undeclared, which the
    sandbox treats as none — fail closed) and the `fs:` declaration, which reads the same way:
    `fs_roots` / `fs_paths` are what the jail may mount, and an absent line yields neither.

    A `secrets:` entry may carry a trailing `?` (e.g. `secrets: FOO_KEY, BAR_TOKEN?`) to mark
    an OPTIONAL secret (D51): injected when the store has it, but the Settings page does not
    prompt for it and its absence is not a "missing credential". It may also bind a name to a
    VERB with `@` (`secrets: DEEPL_API@credentials`, R2622): injected only while that verb
    runs, so a verb-dispatched util's credentials stop being the union of all its verbs' needs.
    Both markers are part of the DECLARATION, never of the variable name: the stripped name
    still appears in `secrets` (so injection and the undeclared-read gate are unchanged), while
    `optional_secrets` and `verb_secrets` carry what each marker said. `parse_secret_entries`
    is the one reader of that grammar.
    """
    m = _SUMMARY_RE.search(src)
    doc = m.group(1).strip() if m else ""
    lines = [ln.strip() for ln in doc.splitlines() if ln.strip()]
    summary = lines[0] if lines else ""
    usage = usage_block(doc)
    tags_line = next((ln for ln in lines if ln.lower().startswith("tags:")), "")
    tags = ([t.strip() for t in tags_line[len("tags:"):].split(",") if t.strip()]
            if tags_line else [])
    sec_line = next((ln for ln in lines if ln.lower().startswith("secrets:")), "")
    sec_raw = [s.strip() for s in sec_line[len("secrets:"):].split(",")
               if s.strip() and s.strip().lower() not in ("(none)", "none")] if sec_line else []
    # A trailing '?' marks an OPTIONAL secret (D51): the sandbox injects it when the store has it
    # but the Settings page never prompts for it and its absence is not a missing credential. The
    # name (marker stripped) still appears in `secrets`, so injection and the undeclared-read gate
    # are unchanged — optionality is purely about consent/prompting, not access. `@verb` (R2622)
    # reads the same way: the bare name stays in `secrets`, and `verb_secrets` carries which
    # verbs may see it (utils_verbs).
    secrets, optional_secrets, verb_secrets = parse_secret_entries(sec_raw)
    calls_line = next((ln for ln in lines if ln.lower().startswith("calls:")), "")
    calls = [c.strip() for c in calls_line[len("calls:"):].split(",")
             if c.strip() and c.strip().lower() not in ("(none)", "none")
             and is_slug(c.strip())] if calls_line else []
    net_line = next((ln for ln in lines if ln.lower().startswith("net:")), "")
    net = net_line[len("net:"):].strip().lower() if net_line else ""
    fs_line = next((ln for ln in lines if ln.lower().startswith("fs:")), "")
    fs = fs_line[len("fs:"):].strip() if fs_line else ""
    fs_roots, fs_paths, _ = parse_fs(fs) if fs else (False, [], [])
    return {"summary": summary, "usage": usage, "tags": tags, "secrets": secrets,
            "optional_secrets": optional_secrets, "verb_secrets": verb_secrets,
            "calls": calls, "net": net,
            "fs": fs, "fs_roots": fs_roots, "fs_paths": fs_paths, "doc": doc}


def widening(old_src: str, new_src: str) -> list[str]:
    """What a revision lets the util reach that it could not before — new secrets, network
    where there was none, new callees, new filesystem reach — as short phrases; empty when the
    revision reaches nothing new. A revision that widens is a new grant in the shape of a bug
    fix, so it is asked about whatever the routine's approval setting says.
    """
    old, new = parse_header(old_src), parse_header(new_src)
    out = [f"the secret {s}" for s in new["secrets"] if s not in old["secrets"]]
    # R2622: unbinding a verb-scoped secret hands it to every verb's callers — the widening
    # R2620 caught by hand, when three service credentials would have reached ~3,900 `gu
    # remote exec` calls to serve one verb. Reported per secret whose scope got wider.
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


# env-var names that smell like credentials — used by header_problems to catch a util that
# reads a secret it never declared (the Settings page can only prompt for DECLARED secrets,
# and the sandbox injects only declared ones). Three read shapes are detected:
#   direct    — os.environ["NAME"] / os.environ.get("NAME") / os.getenv("NAME")
#   indirect  — VAR = "NAME"  then  os.environ[VAR] / os.getenv(VAR)  (the `gu claude`
#               pattern: TOKEN_VAR = "CLAUDE_CODE_OAUTH_TOKEN"; a var-keyed read alone can't
#               name the secret, so we resolve module-level string-literal constants)
#   grouped   — KEYS = ("A_PASS", "B_TOKEN", …)  then  for k in KEYS: os.environ.get(k)
#               (the `ftp` pattern: a loop var over a tuple/list of names — when the env key is
#               a var we cannot pin to ONE literal, every credential-shaped name grouped in a
#               module-level tuple/list counts as read; err toward "declare it")
_ENV_READ = r"""os\.(?:environ(?:\.get\(|\[)|getenv\()\s*"""
_SECRETISH = re.compile(_ENV_READ + r"""["']([A-Z][A-Z0-9_]*)["']""")
_ENV_VAR_KEY = re.compile(_ENV_READ + r"""([A-Za-z_][A-Za-z0-9_]*)\b""")
_CONST_ASSIGN = re.compile(r"""^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["']([A-Z][A-Z0-9_]*)["']""",
                           re.MULTILINE)
_GROUP_ASSIGN = re.compile(r"""^\s*[A-Za-z_][A-Za-z0-9_]*\s*=\s*[(\[]([^)\]]*)[)\]]""",
                           re.MULTILINE)
_LITERAL = re.compile(r"""["']([A-Z][A-Z0-9_]*)["']""")
_SECRET_HINT = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASS|CREDENTIAL)S?$")


def _secrets_read(content: str) -> set[str]:
    """Credential-shaped env var NAMES the code reads — directly, indirectly through a
    module-level string constant, or (when the env key is a variable we can't pin to one
    literal, e.g. a loop var) any credential-shaped name grouped in a tuple/list constant.
    """
    used = {v for v in _SECRETISH.findall(content) if _SECRET_HINT.search(v)}
    consts = dict(_CONST_ASSIGN.findall(content))
    var_keys = _ENV_VAR_KEY.findall(content)
    for var in var_keys:
        literal = consts.get(var)
        if literal and _SECRET_HINT.search(literal):
            used.add(literal)
    # A var-keyed env read that resolves to no single constant (a loop over a tuple of names):
    # count every credential-shaped literal grouped in a module-level tuple/list, since we can't
    # tell which one the loop touches. Only triggers when such an unresolved read exists.
    if any(var not in consts for var in var_keys):
        for group in _GROUP_ASSIGN.findall(content):
            used |= {lit for lit in _LITERAL.findall(group) if _SECRET_HINT.search(lit)}
    return used


def undeclared_secrets(content: str) -> list[str]:
    """Credential-looking env vars the code reads but the docstring `secrets:` line does
    not declare — the gap header_problems rejects.
    """
    declared = {s.upper() for s in parse_header(content)["secrets"]}
    return sorted(_secrets_read(content) - declared)


def header_problems(content: str) -> list[str]:
    """Doc-standard gate for saving a util. The docstring header is the util's ONLY
    machine-read surface (catalog, Settings secrets page, the sandbox): it must carry a
    summary, a usage: block naming at least one invocation, at least one tag, a
    secrets: declaration covering every
    credential-looking env var the code reads, a net: declaration, and an fs: declaration.
    Comment-form `# secrets:` lines above the docstring are invisible to the parser —
    that is exactly the failure this gate stops.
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
    # A `NAME@verb` scope (R2622) is only enforceable against the verb vocabulary the util's
    # own `usage:` block declares — that block IS the dispatch table the engine reads, so a
    # binding to an unlisted verb would withhold the secret on every call and look exactly
    # like a credential nobody provisioned. Caught here, at save time, for one edit.
    from .utils_verbs import declared_verbs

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
    # `calls:` names slugs and nothing else. parse_header drops what is not a slug, so a line
    # like `calls: (none — standalone; sibling of page-fetch)` parses as "calls nothing" and the
    # prose rides along invisibly — right today by accident, and a silent miss the day one of
    # those words IS a util name. Say so at authoring time, where it costs one edit.
    doc_lines = [ln.strip() for ln in h["doc"].splitlines() if ln.strip()]
    calls_value = next((ln[len("calls:"):].strip() for ln in doc_lines
                        if ln.lower().startswith("calls:")), "")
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
