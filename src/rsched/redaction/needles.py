"""Every credential VALUE this instance stores, as the bytes a file would hold it in — the
needle set a daemon-side screen matches with — and the coverage statement saying which sources
could be read. A needle is a WHOLE stored value of at least `REDACT_MIN_CHARS` and never a
prefix, so a screen is no search oracle; values never leave this module, only the names they
are stored under. Every store path and key shape comes from the module that owns it, so a
store renamed by its owner cannot leave a stale literal here that quietly stops matching.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from rsched.connections import store as conn_store
from rsched.core import paths
from rsched.scheduling.triggers import webhook_tokens
from rsched.secrets import store as secret_store

from .marker import REDACT_MIN_CHARS, redaction

#: A config-file (or connections.json) key whose VALUE is a credential: `token`,
#: `routine_token`, an endpoint's `api_key`, and by the same suffix rule any `*_secret` or
#: `*_password`. A suffix rule, because an exact-name set lets `routine_token` through.
SECRET_KEY_RE = re.compile(r"(?:^|_)(?:token|api_key|secret|password)$")
#: A Secrets-store NAME (or a field inside a JSON-map value) that holds a credential. The
#: store keeps plain settings beside credentials (an address, a user name, a site), so the
#: NAME says which value grants access. Broader than SECRET_KEY_RE because operators name
#: credentials `…_UTIL_KEY`, `…_PASS`, `…_API_HASH`, `…_API`.
CREDENTIAL_NAME_RE = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASS|PWD|HASH|API|AUTH|CREDENTIAL)S?$", re.IGNORECASE)
#: The password inside a `scheme://user:password@host` value.
URL_PASSWORD_RE = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/:@]+:)([^\s/@]+)(@)", re.IGNORECASE)
#: What the config's redactor writes in place of a credential — never a needle.
REDACTED = "REDACTED"
#: The sources a coverage statement accounts for. A screen is `full` only when every one of
#: them was read BY VALUE; any other state is `partial`, and a partial screen may never call a
#: file clean (`filescreen`).
SOURCES = ("config", "central_store", "scoped_stores", "oauth_connections", "webhook_tokens")

#: (the name a credential is stored under, its value)
Pairs = list[tuple[str, str]]


@dataclass
class Needles:
    """Credential bytes to match, the names behind each, and what could be read.

    `by_bytes` maps the exact bytes a file would carry a credential in — verbatim UTF-8, and
    the JSON-escaped spelling when that differs — to the names it is stored under.
    """

    by_bytes: dict[bytes, list[str]] = field(default_factory=dict)
    #: source -> True (read by value) | "unreadable" (counted, never matched)
    read: dict[str, bool | str] = field(default_factory=dict)
    #: source -> the OSError that denied it, for the operator's own diagnosis
    denied: dict[str, str] = field(default_factory=dict)

    def add(self, value: str, name: str) -> None:
        """Record one stored credential under the name it is stored as. A value under the
        floor and the config redactor's own marker are skipped.
        """
        if not isinstance(value, str) or len(value) < REDACT_MIN_CHARS or value == REDACTED:
            return
        for raw in self._spellings(value):
            self.by_bytes.setdefault(raw, [])
            if name not in self.by_bytes[raw]:
                self.by_bytes[raw].append(name)

    @staticmethod
    def _spellings(value: str) -> list[bytes]:
        """Verbatim, plus the JSON-escaped form when it differs: a multi-line private key
        inside a .json file is stored escaped, where the raw spelling never occurs.
        """
        out = [value.encode("utf-8")]
        escaped = json.dumps(value)[1:-1].encode("utf-8")
        if escaped != out[0]:
            out.append(escaped)
        return out

    @property
    def longest(self) -> int:
        """The longest needle in bytes — the overlap a chunked read must carry to find a
        credential straddling a chunk boundary.
        """
        return max((len(b) for b in self.by_bytes), default=0)

    def names_for(self, raw: bytes) -> list[str]:
        """The names the needle `raw` is stored under."""
        return list(self.by_bytes.get(raw, ()))

    @staticmethod
    def marker_name(label: str) -> str:
        """The name a redaction marker carries for a needle stored under `label`. A label
        names its source (`config endpoints.api_key`, `routine alpha's secret TOKEN`); only
        the central store's plain `secret NAME` would stutter inside the marker, so that
        prefix alone is dropped.
        """
        return label.removeprefix("secret ")

    def redact(self, text: str) -> str:
        """`text` with every needle it carries replaced by `[secret NAME redacted]`.

        Longest first, so a value containing another is replaced whole. A needle that is not
        valid UTF-8 cannot occur in a str and is skipped.
        """
        for raw in sorted(self.by_bytes, key=len, reverse=True):
            try:
                value = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if value and value in text:
                text = text.replace(value, redaction(self.marker_name(self.by_bytes[raw][0])))
        return text

    @property
    def coverage(self) -> str:
        """`full` only when every source in SOURCES was read by value."""
        return "full" if all(self.read.get(s) is True for s in SOURCES) else "partial"

    def unreadable(self) -> list[str]:
        """The sources that were not read by value."""
        return sorted(s for s in SOURCES if self.read.get(s) is not True)


def _keyed_values(data: object, name_re: re.Pattern[str], path: str = "") -> Pairs:
    """(dotted key path, value) for every scalar whose KEY `name_re` names a credential, plus
    the password of any `scheme://user:password@host` value anywhere in the tree.
    """
    out: Pairs = []
    if isinstance(data, dict):
        for key, value in data.items():
            here = f"{path}.{key}" if path else str(key)
            if isinstance(value, str):
                if name_re.search(str(key)):
                    out.append((here, value))
                found = URL_PASSWORD_RE.search(value)
                if found:
                    out.append((f"{here} (URL password)", found.group(2)))
            else:
                out += _keyed_values(value, name_re, here)
    elif isinstance(data, list):
        for i, item in enumerate(data):
            out += _keyed_values(item, name_re, f"{path}[{i}]")
    return out


def _store_credentials(store: dict[str, str], label: str) -> Pairs:
    """Which values of a Secrets store are credentials: the ones whose NAME says so, the ones
    whose JSON-map FIELD name says so, and any value spanning lines (a private key).
    """
    out: Pairs = []
    for name, value in store.items():
        if value.strip().startswith("{"):
            try:
                inner = json.loads(value)
            except ValueError:
                inner = None
            if isinstance(inner, dict):
                out += [(f"{label} {name}.{k}", v)
                        for k, v in _keyed_values(inner, CREDENTIAL_NAME_RE)]
                continue
        if CREDENTIAL_NAME_RE.search(name) or "\n" in value:
            out.append((f"{label} {name}", value))
    return out


def _config_pairs(config_path: Path) -> Pairs:
    data = (yaml.safe_load(config_path.read_text(encoding="utf-8"))
            if config_path.is_file() else {})
    if not isinstance(data, dict):
        return []
    return [(f"config {key}", value) for key, value in _keyed_values(data, SECRET_KEY_RE)]


def _central_pairs() -> Pairs:
    return _store_credentials(secret_store.load_secrets(), "secret")


def _scoped_pairs() -> Pairs:
    scoped = secret_store.secrets_path().parent / secret_store.SCOPED_DIR
    out: Pairs = []
    # `iterdir`, never `glob`: on a directory access is denied for, glob swallows the
    # PermissionError and yields nothing, so a store nobody could look at would read as an
    # empty one and coverage would say `full`. `is_dir` does not hide the denial either.
    for entry in sorted(scoped.iterdir()) if scoped.is_dir() else []:
        if entry.suffix == ".env":
            out += _store_credentials(secret_store.load_routine_secrets(entry.stem),
                                      f"routine {entry.stem}'s secret")
    return out


def _connection_pairs() -> Pairs:
    path = conn_store.connections_path()
    if not path.exists():
        return []
    grants = json.loads(path.read_text(encoding="utf-8"))
    return [(f"connection {key}", value) for key, value in _keyed_values(grants, SECRET_KEY_RE)]


def _webhook_pairs(homes: tuple[Path, ...]) -> Pairs:
    """The webhook token of every routine directly under `homes` — the one credential the
    scheduler itself writes into a routine's own tree.
    """
    out: Pairs = []
    for home in homes:
        if not Path(home).is_dir():
            continue
        for routine_yaml in sorted(Path(home).glob("*/routine.yaml")):
            slug = routine_yaml.parent.name
            if slug.startswith("."):
                continue
            try:
                data = yaml.safe_load(routine_yaml.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, yaml.YAMLError):
                continue        # a routine.yaml nobody can parse holds no token to match
            out += [(f"routine {slug}'s webhook token", token)
                    for token in webhook_tokens(data)]
    return out


def _read_by_value(needles: Needles, source: str, read: Callable[[], Pairs]) -> None:
    """Read one source, or record it as unreadable. An OSError is the expected denial (a
    store the daemon's own user cannot read); a parse error is a defect in the store and is
    raised, never folded into a coverage label.
    """
    try:
        pairs = read()
    except OSError as exc:
        needles.read[source] = "unreadable"
        needles.denied[source] = f"{type(exc).__name__}: {exc}"
        return
    needles.read[source] = True
    for name, value in pairs:
        needles.add(value, name)


def collect(config_path: Path | None = None,
            routines_homes: tuple[Path, ...] = ()) -> Needles:
    """Every credential this instance stores, as needles, with a coverage statement.

    An unreadable store never raises: the screen says `partial` and goes on matching the
    rest, because refusing would leave the caller comparing nothing at all. Webhook tokens
    are swept from `routines_homes`, or from the config dir when none is given.
    """
    needles = Needles()
    cfg_path = Path(config_path) if config_path else paths.config_file()
    homes = routines_homes or (cfg_path.parent,)
    _read_by_value(needles, "config", lambda: _config_pairs(cfg_path))
    _read_by_value(needles, "central_store", _central_pairs)
    _read_by_value(needles, "scoped_stores", _scoped_pairs)
    _read_by_value(needles, "oauth_connections", _connection_pairs)
    _read_by_value(needles, "webhook_tokens", lambda: _webhook_pairs(homes))
    return needles


def secret_names(needles: Needles) -> dict[str, object]:
    """The outward-facing shape: coverage, the sources that could not be read, and how many
    needles the screen is matching with — never a value, and never which name holds which.
    """
    return {
        "coverage": needles.coverage,
        "unreadable": needles.unreadable(),
        "denied": dict(needles.denied),
        "credentials_matched_against": len(needles.by_bytes),
    }
