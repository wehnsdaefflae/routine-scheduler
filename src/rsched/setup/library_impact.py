"""The REVERSE reading of the setup surface: who depends on this library document, and would
this change break them? There is one copy of every util and rule, so a revision reaches every
holder at its next run — which is also how a routine nobody touched can stop working overnight.

The break analysis is NOT a per-kind diff of headers and frontmatter: each holder's surface is
computed against the CURRENT library and against the PROPOSED one, and whoever gains a blocking
or interrupting row is reported. One function read forwards, twice — so the approval question
and the routine page can never disagree about what a gap means.
"""

from __future__ import annotations

import hashlib
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from rsched.config import RoutineConfig, ServerConfig, load_routine
from rsched.permissions.capabilities import split_util_verb
from rsched.permissions.declarations import read_library_requires
from rsched.utils import calltree

from .capabilities import held_utils
from .nodes import BLOCKS, INTERRUPTS, NOTE
from .surface import routine_surface

#: Which library subdirectory each writable kind lives in.
_KIND_DIR = {"util": "utils", "rule": "rules", "permission": "permissions"}

#: What a holder GAINS that the question must show: a gap, or the one settled state that is not
#: a gap and still changes what the holder gets — a routine that DECLINED a secret the change
#: newly needs really does not get that credential. The difference is in the WORDING
#: (`impact_lines`), never in a second rule about when a decline counts.
_GAP_SEVERITIES = (BLOCKS, INTERRUPTS)
_DECLINED_STATE = "denied"


def _routine_dirs(server: ServerConfig) -> list[Path]:
    """Every routine dir of the instance, by name; none for a server with no routines home."""
    home = getattr(server, "routines_home", None)
    if not home or not Path(home).is_dir():
        return []
    return sorted(p for p in Path(home).iterdir()
                  if p.is_dir() and not p.name.startswith(".") and (p / "routine.yaml").is_file())


@contextmanager
def _shadow_library(real: Path, kind: str, name: str, content: str | None) -> Iterator[Path]:
    """A library that is the real one with ONE document replaced (or, for `content=None`,
    removed). Built from symlinks — one per util directory and per doc — so shadowing costs
    milliseconds and copies nothing.
    """
    with tempfile.TemporaryDirectory(prefix="rsched-impact-") as tmp:
        shadow = Path(tmp)
        for sub in ("utils", "permissions", "rules"):
            src = real / sub
            dst = shadow / sub
            dst.mkdir(parents=True, exist_ok=True)
            if not src.is_dir():
                continue
            for entry in src.iterdir():
                replacing = (sub == _KIND_DIR.get(kind)
                             and entry.name == (name if kind == "util" else f"{name}.md"))
                if not replacing:
                    (dst / entry.name).symlink_to(entry)
        if content is not None:
            target = shadow / _KIND_DIR[kind]
            if kind == "util":
                (target / name).mkdir(parents=True, exist_ok=True)
                (target / name / "main.py").write_text(content, encoding="utf-8")
            else:
                (target / f"{name}.md").write_text(content, encoding="utf-8")
        yield shadow


def _unmet(surface: dict) -> set[str]:
    return {f"{n['severity']}:{n['id']}" for n in surface["nodes"]
            if n["severity"] in _GAP_SEVERITIES or n.get("state") == _DECLINED_STATE}


def _holds(server: ServerConfig, cfg: RoutineConfig, kind: str, name: str) -> bool:
    """Does this routine hold the named document? A util is held through its whole call tree,
    which includes the held util itself.
    """
    if kind == "rule":
        return name in (cfg.rules or [])
    if kind == "permission":
        return name in (cfg.permissions or [])
    return any(name in calltree.util_needs(server.libraries_home, held).tree
               for held in {split_util_verb(e)[0] for e in held_utils(cfg)})


def holders(server: ServerConfig, kind: str, name: str) -> list[str]:
    """Every routine that would feel a change to this document, by slug.

    For a util that is "holds it as a reserved util", INCLUDING transitively: a `calls:` line
    pulls its callees' secrets and filesystem needs into the same jail, so revising a util a
    routine never names can still change what the util it DOES name requires.
    """
    out: list[str] = []
    for d in _routine_dirs(server):
        cfg, _ = load_routine(d)
        if cfg is not None and _holds(server, cfg, kind, name):
            out.append(cfg.slug)
    return out


def _reserved_by(server: ServerConfig, name: str) -> tuple[list[str], list[str]]:
    """Which library permission docs reserve this util — `(whole, verbs)`. A BARE name in a
    doc's `requires.utils` reserves the whole util, `name:verb` that one verb; a verb
    reservation is dropped once some doc reserves the util whole, exactly as the grant policy
    drops it, so two readers of one library cannot disagree about what is gated.
    """
    whole: set[str] = set()
    verbs: set[str] = set()
    for slug, req in read_library_requires(Path(server.permissions_home)).items():
        for entry in req.get("utils") or []:
            bare, verb = split_util_verb(entry)
            if bare != name:
                continue
            if verb:
                verbs.add(verb)
            else:
                whole.add(slug)
    return sorted(whole), ([] if whole else sorted(verbs))


def _reach(server: ServerConfig, kind: str, name: str) -> dict | None:
    """WHO MAY CALL this util, which is not who HOLDS it — None for a rule or a permission.

    `holders` answers "who holds a RESERVED grant", and a util is reserved only where some
    permission doc requires it; every other util is callable by every routine, so its empty
    holder list must not read as "reaches nobody". A SECOND fact rather than a wider holder
    list: an open util's needs enter no routine's surface, so listing the fleet as holders
    would pair it with a break analysis that has nothing to say.
    """
    if kind != "util":
        return None
    whole, verbs = _reserved_by(server, name)
    return {"open_to_all": not whole, "gated_by": whole, "gated_verbs": verbs,
            "fleet": len(_routine_dirs(server))}


def impact(server: ServerConfig, kind: str, name: str, content: str | None) -> dict:
    """What writing `content` to `<kind>/<name>` would do to the routines that hold it —
    `{holders, breaks, unaffected, reach, digest}`. `content=None` means DELETION. `breaks`
    names each holder that gains a row, with the rows it gains.

    `digest` fingerprints the answer — who holds the document and what each broken holder
    gains. The web save carries it back and the write is refused if it no longer matches, so a
    library that moved between preview and save re-prompts instead of letting somebody approve
    an impact they were never shown.
    """
    who = holders(server, kind, name)
    breaks: list[dict] = []
    unaffected: list[str] = []
    if who:
        by_slug = {d.name: d for d in _routine_dirs(server)}
        with _shadow_library(Path(server.libraries_home), kind, name, content) as shadow:
            for slug in who:
                d = by_slug.get(slug)
                if d is None:
                    continue
                cfg, _ = load_routine(d)
                if cfg is None:
                    continue
                try:
                    before = _unmet(routine_surface(server, cfg))
                    after = _unmet(routine_surface(server, cfg, libraries_home=shadow))
                except (OSError, ValueError):
                    continue          # a diagnostic must never be the reason a write fails
                gained = sorted(after - before)
                if gained:
                    breaks.append({"slug": slug, "gains": gained})
                else:
                    unaffected.append(slug)
    payload = f"{kind}:{name}:{sorted(who)}:{[(b['slug'], b['gains']) for b in breaks]}"
    return {"holders": who, "breaks": breaks, "unaffected": unaffected,
            "reach": _reach(server, kind, name),
            "digest": hashlib.sha256(payload.encode()).hexdigest()[:16]}


def impact_lines(result: dict) -> list[str]:
    """The impact as flat text — what the approval question appends and the CLI prints."""
    reached = result.get("reach") or {}
    if not result["holders"]:
        if reached.get("open_to_all") and reached.get("fleet"):
            # never "binds no routine yet" for an open util: none holds a grant because none is
            # needed. An EMPTY fleet keeps the plain wording — nothing can call it there.
            every = f"every routine ({reached['fleet']}) may call it"
            return [f"reserved by no permission doc — {every}"]
        return ["binds no routine yet"]
    out = [f"binds: {', '.join(result['holders'])}"]
    if reached.get("open_to_all") and reached.get("gated_verbs"):
        out.append(f"only {', '.join(reached['gated_verbs'])} is reserved — every routine "
                   f"({reached['fleet']}) may call its other verbs")
    broke = False
    for b in result["breaks"]:
        for gained in b["gains"]:
            severity, _, eid = gained.partition(":")
            if severity == NOTE:
                # a holder that DECLINED this entity: the line says what the decline costs
                # rather than calling it broken, and proposes no reverting of the decision
                out.append(f"{b['slug']}: {eid} declined, so this util will not work there")
            else:
                broke = True
                out.append(f"BREAKS {b['slug']}: {eid} ({severity})")
    if not broke:
        out.append("breaks none of them")
    return out
