# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml"]
# ///
"""instance-export — mirror this instance's routines + sanitized config into the library repo tree.

usage: gu instance-export DEST [--routines-home PATH] [--config PATH] [--json]
calls: (none)
secrets: (none)
tags: sync, backup, meta
net: outbound
fs: roots

Stages the instance-owned part of an off-box copy into DEST, the working tree of the library repo
(normally ~/.local/share/routine-scheduler-libraries, which already holds workflows/, rules/,
permissions/, playbooks/ and utils/). Run it right before `git sync` on DEST.

  DEST/routines/<slug>/     every routine under --routines-home (default ~/routines) minus its
                            transient run state (runs/, inbox/, questions/, status.json, caches,
                            mounts). A routine that is a git repo is listed through ITS OWN git
                            view, so what its .gitignore keeps out never reaches the mirror.
  DEST/config/config.yaml   the server config (default ~/.config/routine-scheduler/config.yaml)
                            with every credential value replaced by REDACTED: any key that is or
                            ends in `token`, `api_key`, `secret` or `password`, and the password
                            of any `scheme://user:password@host` URL.

Rsync-like: a file gone from the source is deleted from DEST. An unreadable file or directory is
skipped and listed in `errors`, never aborting the rest. A file of MAX_FILE_BYTES (10 MiB) or more
is not mirrored, since a git remote refuses a push for one oversized blob; it is listed in
`oversize`.

NOTHING IT WRITES CARRIES A CREDENTIAL THE INSTANCE HOLDS, wherever in a routine's tree it sits.
The credentials are read beside --config first: the config's own, the central Secrets store
(`secrets.env`) and every routine's own (`secrets.d/<slug>.env`), the OAuth connections
(`connections.json`) and every routine's webhook tokens. A `routine.yaml` has its webhook tokens
redacted, listed in `redacted`. Any OTHER file containing one of the values, verbatim or
JSON-escaped, is WITHHELD: never written, pruned from DEST, and listed in `withheld` with the NAME
of what it carries (never the value) and `was_mirrored` when an earlier export had put it there,
which means that credential has left the machine. It is withheld rather than doctored because it
is the routine's defect to fix, and the next export mirrors it again.

A Secrets-store value counts as a credential when its name, or its field inside a JSON map, says
so (CREDENTIAL_NAME_RE) or when it spans lines; the store also keeps plain settings that sit in
routine files by design. A filesystem path never counts, and neither does a value under 8
characters, which is too likely to be an ordinary word.

The export FAILS CLOSED: a config or store it cannot read or parse refuses the whole export. The
scheduler's sandbox hides those stores from every util, so under it an instance that has any is
refused; the export runs where it may read them.

--selftest is an offline pass over a fake instance."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import yaml

#: Transient run state, generated caches and external mount points, at any depth of a routine.
EXCLUDE = {"runs", ".git", "inbox", "questions", "status.json", ".venv", ".util_outputs", "mnt"}
MAX_FILE_BYTES = 10 * 1024 * 1024

# What the scheduler's own modules define, copied because a uv script cannot import them and held
# equal to them by tests/seeds/test_instance_export.py.
SECRETS_FILE = "secrets.env"           # rsched.secrets.store
SCOPED_DIR = "secrets.d"               # rsched.secrets.store: one <slug>.env per routine
CONNECTIONS_FILE = "connections.json"  # rsched.connections.store
MIN_SECRET_CHARS = 8                   # rsched.redaction.marker.REDACT_MIN_CHARS
REDACTED = "REDACTED"
#: A key of the config or of connections.json whose value is a credential. A SUFFIX rule, because
#: an exact-name set lets `routine_token` through. Not for routine.yaml, where a run gate's
#: `password_secret` holds the NAME of a secret.
SECRET_KEY_RE = re.compile(r"(?:^|_)(?:token|api_key|secret|password)$")
#: A Secrets-store name, or a field inside a JSON-map value, that holds a credential. Broader than
#: SECRET_KEY_RE because operators choose these names: `…_UTIL_KEY`, `…_PASS`, `…_API_HASH`.
CREDENTIAL_NAME_RE = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|PWD|HASH|API|AUTH|CREDENTIAL)S?$", re.IGNORECASE)
URL_PASSWORD_RE = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/:@]+:)([^\s/@]+)(@)", re.IGNORECASE)

#: (the name a credential is stored under, its value)
Pairs = list[tuple[str, str]]


# --------------------------------------------------------------- the credentials it holds ---

def read_store(path: Path) -> dict[str, str]:
    """One Secrets-store file as {NAME: value}, parsed like the scheduler's own reader. A
    missing file is an empty store; an unreadable one raises."""
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key.strip()):
            out[key.strip()] = _decode_store_value(value)
    return out


def _decode_store_value(raw: str) -> str:
    """A double-quoted value is JSON (how a multi-line key is stored); anything else is stripped
    of whitespace and simple wrapping quotes."""
    value = raw.strip()
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        try:
            decoded = json.loads(value)
        except ValueError:
            decoded = None
        if isinstance(decoded, str):
            return decoded
    return value.strip('"').strip("'")


def _is_credential(key: object, value: object, name_re: re.Pattern[str]) -> bool:
    return (isinstance(key, str) and name_re.search(key) is not None
            and isinstance(value, (str, int, float)) and not isinstance(value, bool))


def _keyed_values(obj: object, name_re: re.Pattern[str], prefix: str = "") -> Pairs:
    """(dotted key path, value) for every scalar under a key `name_re` names a credential, and
    for the password of every `scheme://user:password@host` URL in any other string."""
    found: Pairs = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if _is_credential(key, value, name_re):
                found.append((path, str(value)))
            else:
                found += _keyed_values(value, name_re, path)
    elif isinstance(obj, list):
        for item in obj:
            found += _keyed_values(item, name_re, prefix)
    elif isinstance(obj, str):
        found += [(f"{prefix} (password in a URL)", m.group(2))
                  for m in URL_PASSWORD_RE.finditer(obj)]
    return found


def _store_credentials(store: dict[str, str], owner: str) -> Pairs:
    """The values of one Secrets store that grant access, by the rule the docstring states."""
    found: Pairs = []
    for name, value in store.items():
        if CREDENTIAL_NAME_RE.search(name) or "\n" in value.strip():
            found.append((f"{owner} {name}", value))
        if value.strip().startswith("{"):
            try:
                fields = json.loads(value)
            except ValueError:
                continue
            found += [(f"{owner} {name}.{path}", leaf)
                      for path, leaf in _keyed_values(fields, CREDENTIAL_NAME_RE)]
    return [(label, value) for label, value in found if not value.startswith(("/", "~/"))]


def _webhook_triggers(routine: object) -> list[dict]:
    """The triggers of a parsed routine.yaml that carry a token, which is a webhook's only auth."""
    triggers = routine.get("triggers") if isinstance(routine, dict) else None
    return [t for t in (triggers if isinstance(triggers, list) else [])
            if isinstance(t, dict) and str(t.get("token") or "").strip()]


def _webhook_tokens(routines_home: Path) -> Pairs:
    found: Pairs = []
    for path in sorted(routines_home.glob("*/routine.yaml")):
        slug = path.parent.name
        if slug.startswith("."):
            continue
        try:
            routine = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue                   # the mirror withholds a routine.yaml it cannot parse
        found += [(f"routine {slug}'s webhook token", str(t["token"]))
                  for t in _webhook_triggers(routine)]
    return found


def load_config(path: Path) -> dict:
    """The server config, or ValueError. A parse error is reported by its place alone: yaml's own
    message quotes the line, which may hold a credential."""
    if not path.is_file():
        raise ValueError(f"{path} not found — the export reads the instance's credentials "
                         "from it and refuses to mirror anything it cannot check")
    try:
        config = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark else ""
        raise ValueError(f"{path} is not valid YAML{where}") from None
    if not isinstance(config, dict):
        raise ValueError(f"{path} is not a YAML mapping")
    return config


def known_credentials(config: dict, config_dir: Path, routines_home: Path) -> dict[str, list[str]]:
    """value → the names it is stored under, for every credential this instance holds. Raises
    when a store cannot be read or parsed."""
    found = [(f"config {path}", value) for path, value in _keyed_values(config, SECRET_KEY_RE)]
    found += _store_credentials(read_store(config_dir / SECRETS_FILE), "secret")
    scoped = config_dir / SCOPED_DIR
    if scoped.is_dir():                # iterdir raises where glob takes a denied one for empty
        for store in sorted(p for p in scoped.iterdir() if p.name.endswith(".env")):
            found += _store_credentials(read_store(store), f"routine {store.stem}'s secret")
    connections = config_dir / CONNECTIONS_FILE
    if connections.exists():
        grants = json.loads(connections.read_text(encoding="utf-8"))
        found += [(f"connection {path}", value)
                  for path, value in _keyed_values(grants, SECRET_KEY_RE)]
    found += _webhook_tokens(routines_home)
    known: dict[str, list[str]] = {}
    for label, value in found:
        if len(value) >= MIN_SECRET_CHARS and value != REDACTED:
            known.setdefault(value, []).append(label)
    return known


class Screen:
    """The known credentials as the bytes a file would hold them in: verbatim, and JSON-escaped
    where that differs (a multi-line key inside a .json file)."""

    def __init__(self, known: dict[str, list[str]]) -> None:
        self._needles = [(form.encode("utf-8"), labels) for value, labels in known.items()
                         for form in {value, json.dumps(value)[1:-1]}]

    def carried(self, data: bytes) -> list[str]:
        """The names of every known credential `data` contains, never the values."""
        return sorted({label for needle, labels in self._needles if needle in data
                       for label in labels})


# ----------------------------------------------------------------------------- redaction ---

def _scrub_urls(value: str) -> tuple[str, int]:
    return URL_PASSWORD_RE.subn(rf"\1{REDACTED}\3", value)


def redact(obj: object) -> int:
    """Blank every credential in the parsed config, in place; how many there were. An empty value
    stays empty: it says that nothing was set."""
    items = (list(obj.items()) if isinstance(obj, dict) else
             list(enumerate(obj)) if isinstance(obj, list) else [])
    hits = 0
    for key, value in items:
        if _is_credential(key, value, SECRET_KEY_RE) and str(value).strip():
            obj[key] = REDACTED        # type: ignore[index]
            hits += 1
        elif isinstance(value, str):
            obj[key], found = _scrub_urls(value)   # type: ignore[index]
            hits += found
        else:
            hits += redact(value)
    return hits


def _dump(data: object) -> bytes:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True).encode("utf-8")


def redact_routine_yaml(data: bytes) -> tuple[bytes, int | None]:
    """A routine.yaml with its webhook tokens redacted, and how many. Untouched bytes when there
    are none, so the mirror stays a byte-identical copy; None when the file does not parse."""
    try:
        routine = yaml.safe_load(data.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        return data, None
    triggers = _webhook_triggers(routine)
    if not triggers:
        return data, 0
    for trigger in triggers:
        trigger["token"] = REDACTED
    return _dump(routine), len(triggers)


# --------------------------------------------------------------------- mirroring routines ---

def _git_listed(routine_dir: Path) -> list[Path] | None:
    """The files the routine's OWN repo tracks or would track, or None when it is no git repo or
    git cannot answer. The routine's .gitignore is its statement of what belongs to it."""
    if not (routine_dir / ".git").is_dir():
        return None
    try:
        done = subprocess.run(["git", "-C", str(routine_dir), "ls-files", "-z", "--cached",
                               "--others", "--exclude-standard"],
                              capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return [routine_dir / rel for rel in done.stdout.split("\0") if rel]


def _wanted_files(routine_dir: Path) -> tuple[list[Path], list[str]]:
    """(every file of the routine that belongs in the mirror, the directories that could not be
    listed): one routine's stray mount must not sink every routine's export."""
    errors: list[str] = []
    files = _git_listed(routine_dir)
    if files is None:
        files = []
        for where, dirs, names in os.walk(routine_dir, onerror=lambda exc: errors.append(str(exc))):
            dirs[:] = [d for d in dirs if d not in EXCLUDE]
            files += [Path(where) / name for name in names]
    return sorted(f for f in files
                  if EXCLUDE.isdisjoint(f.relative_to(routine_dir).parts)), errors


@dataclass
class RoutineMirror:
    """One pass over the routines home into `dest`: what it wrote, and why it left out the rest.
    `keep` is every path that belongs in `dest`; whatever else is there is pruned at the end."""

    dest: Path
    screen: Screen
    keep: set[Path] = field(default_factory=set)
    exported: list[dict] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    oversize: list[dict] = field(default_factory=list)
    withheld: list[dict] = field(default_factory=list)
    redacted: list[dict] = field(default_factory=list)

    def add_routine(self, routine_dir: Path) -> None:
        files, errors = _wanted_files(routine_dir)
        self.errors += errors
        counts = {"copied": 0, "unchanged": 0}
        for src in files:
            rel = Path(routine_dir.name) / src.relative_to(routine_dir)
            try:
                data = self._read(src, rel)
            except OSError as exc:
                self.errors.append(f"{src}: {exc}")
                self._keep_unread(rel)
                continue
            if data is not None and src == routine_dir / "routine.yaml":
                data = self._redact(data, rel)
            if data is not None and (outcome := self._write(data, rel)):
                counts[outcome] += 1
        self.exported.append({"slug": routine_dir.name, **counts})

    def _read(self, src: Path, rel: Path) -> bytes | None:
        """The file's bytes; None for what is no regular file or is too big to mirror."""
        if src.is_symlink() or not src.is_file():
            return None
        size = src.stat().st_size
        if size >= MAX_FILE_BYTES:
            self.oversize.append({"path": str(rel), "bytes": size})
            return None
        return src.read_bytes()

    def _redact(self, data: bytes, rel: Path) -> bytes | None:
        data, hits = redact_routine_yaml(data)
        if hits is None:
            self._withhold(rel, ["an unparseable routine.yaml, whose credentials cannot be "
                                 "redacted"])
            return None
        if hits:
            self.redacted.append({"path": str(rel), "values": hits})
        return data

    def _write(self, data: bytes, rel: Path) -> str:
        """"copied", "unchanged", or "" when the file is withheld."""
        carries = self.screen.carried(data)
        if carries:
            self._withhold(rel, carries)
            return ""
        self.keep.add(rel)
        target = self.dest / rel
        if target.is_file() and target.read_bytes() == data:
            return "unchanged"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return "copied"

    def _withhold(self, rel: Path, carries: list[str]) -> None:
        self.withheld.append({"path": str(rel), "carries": carries,
                              "was_mirrored": (self.dest / rel).is_file()})

    def _keep_unread(self, rel: Path) -> None:
        """A transient read fault never prunes the mirrored copy, unless that copy itself carries
        a credential."""
        copy = self.dest / rel
        carries = self.screen.carried(copy.read_bytes()) if copy.is_file() else []
        if carries:
            self._withhold(rel, carries)
        else:
            self.keep.add(rel)

    def prune(self) -> int:
        """Delete from `dest` what this pass did not keep; how many files went."""
        removed = 0
        for path in sorted(self.dest.rglob("*"), reverse=True):    # a directory after its files
            if path.is_file() and path.relative_to(self.dest) not in self.keep:
                path.unlink()
                removed += 1
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
        return removed


def export_routines(routines_home: Path, dest: Path, screen: Screen) -> dict:
    """Mirror each routine's persistent tree into dest/<slug>/ (copy + prune)."""
    mirror = RoutineMirror(dest, screen)
    dirs = [p for p in routines_home.iterdir() if p.is_dir()] if routines_home.is_dir() else []
    for routine_dir in sorted(dirs):
        if routine_dir.name.startswith("."):
            mirror.skipped.append(routine_dir.name)
        else:
            mirror.add_routine(routine_dir)
    return {"exported": mirror.exported, "skipped": mirror.skipped, "removed": mirror.prune(),
            "slugs": [e["slug"] for e in mirror.exported], "errors": mirror.errors,
            "oversize": mirror.oversize, "withheld": mirror.withheld,
            "redacted": mirror.redacted}


# ----------------------------------------------------------------------------- the export ---

def export_config(config: dict, dest: Path, screen: Screen) -> dict:
    """The redacted config at `dest`, or no config there at all when one of the instance's
    credentials survives redaction, under a key that does not say it holds one."""
    hits = redact(config)
    data = _dump(config)
    carries = screen.carried(data)
    if carries:
        dest.unlink(missing_ok=True)
        return {"exported": False, "reason": "it still carries a credential after redaction",
                "carries": carries}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return {"exported": True, "redacted_values": hits}


def run(dest: str, routines_home: str, config: str) -> dict:
    """The whole export. Every credential source is read before anything is written."""
    dest_path = Path(dest).expanduser()
    if not dest_path.is_dir():
        raise ValueError(f"DEST {dest_path} is not a directory (clone/create the library repo "
                         "first)")
    config_path, home = Path(config).expanduser(), Path(routines_home).expanduser()
    parsed = load_config(config_path)
    screen = Screen(known_credentials(parsed, config_path.parent, home))
    return {"dest": str(dest_path),
            "routines": export_routines(home, dest_path / "routines", screen),
            "config": export_config(parsed, dest_path / "config" / "config.yaml", screen)}


# --------------------------------------------------------------------------- command line ---

def summary(result: dict) -> str:
    """The report without --json: one line, naming every file that was left out."""
    routines, config = result["routines"], result["config"]
    parts = [f"exported {len(routines['exported'])} routines "
             f"({routines['removed']} stale files pruned)",
             "config sanitized" if config["exported"] else
             f"config NOT exported ({config['reason']}: {', '.join(config['carries'])})"]
    if routines["errors"]:
        parts.append(f"{len(routines['errors'])} errors")
    if routines["oversize"]:
        parts.append(f"{len(routines['oversize'])} oversize file(s) NOT mirrored: "
                     + ", ".join(o["path"] for o in routines["oversize"]))
    if routines["withheld"]:
        parts.append(
            f"{len(routines['withheld'])} file(s) WITHHELD, each carrying a live credential: "
            + ", ".join(f"{w['path']} ({', '.join(w['carries'])}"
                        + (" — ALREADY IN THE REPO: rotate it" if w["was_mirrored"] else "") + ")"
                        for w in routines["withheld"]))
    if routines["redacted"]:
        parts.append("credentials redacted in "
                     + ", ".join(r["path"] for r in routines["redacted"]))
    return "; ".join(parts)


def selftest() -> int:
    """One export of a fake instance; tests/seeds/test_instance_export.py in the scheduler's repository
    holds the scenarios."""
    with tempfile.TemporaryDirectory() as tmp:
        config, dest = Path(tmp) / "config.yaml", Path(tmp) / "library"
        state = Path(tmp) / "home/demo/state"
        state.mkdir(parents=True)
        dest.mkdir()
        config.write_text("bind: 127.0.0.1\ntoken: console-token-1\n", encoding="utf-8")
        (state / "notes.md").write_text("plain\n", encoding="utf-8")
        (state / "copy.yaml").write_text("token: console-token-1\n", encoding="utf-8")
        result = run(str(dest), str(Path(tmp) / "home"), str(config))
        assert result["config"] == {"exported": True, "redacted_values": 1}, result
        assert result["routines"]["withheld"] == [
            {"path": "demo/state/copy.yaml", "carries": ["config token"],
             "was_mirrored": False}], result
        mirrored = {str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file()}
        assert mirrored == {"config/config.yaml", "routines/demo/state/notes.md"}, mirrored
        assert "console-token-1" not in (dest / "config/config.yaml").read_text(encoding="utf-8")
    print("selftest: ok", file=sys.stderr)
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        prog="gu instance-export",
        description="Stage routines + sanitized config into the library repo tree.")
    p.add_argument("dest", nargs="?", help="library repo working tree (the export target)")
    p.add_argument("--routines-home", default="~/routines", help="default ~/routines")
    p.add_argument("--config", default="~/.config/routine-scheduler/config.yaml",
                   help="server config to sanitize + export; its Secrets stores sit beside it")
    p.add_argument("--json", action="store_true")
    p.add_argument("--selftest", action="store_true")
    args = p.parse_args()
    if args.selftest:
        return selftest()
    if not args.dest:
        p.error("provide DEST (the library repo working tree)")
    try:
        result = run(args.dest, args.routines_home, args.config)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result) if args.json else summary(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
