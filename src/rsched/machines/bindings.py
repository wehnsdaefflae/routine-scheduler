"""A routine's machine BINDINGS, resolved into what the reserved `remote` util receives.

The catalog of SSH-reachable hosts is operator config (`ServerConfig.machines`); a routine's
`machines:` list names the ones it may reach, and a run only ever reads the result. Two env
vars carry a binding, both injected only into a util that declares them: `RSCHED_MACHINES`
(non-secret connection metadata) and `RSCHED_MACHINE_KEYS` (`{name: private-key PEM}`, the one
credential — the catalog itself holds only the NAME of the secret, `key_var`).
"""

from __future__ import annotations

import json

from rsched.config import MachineConfig
from rsched.secrets import secrets as secret_store

#: The two env vars. Nobody SETS them: they are assembled from the catalog and each machine's
#: `key_var` secret, so the "needed secrets" prompt must not ask for them.
MACHINES_VAR = "RSCHED_MACHINES"
MACHINE_KEYS_VAR = "RSCHED_MACHINE_KEYS"


def machine_env_vars() -> set[str]:
    """The engine-injected env var names — never offered to the user as store secrets."""
    return {MACHINES_VAR, MACHINE_KEYS_VAR}


def machine_public(mac: MachineConfig, *, key_set: bool, name: str | None = None) -> dict:
    """One machine's non-secret connection metadata, as the `remote` util and the Settings
    cards read it. Never the private key: `key_set` only says whether its secret is populated.
    `name` overrides `mac.name` with the catalog key, so a resolution never depends on the
    loader having filled the name in.
    """
    return {"name": name if name is not None else mac.name,
            "host": mac.host, "user": mac.user, "port": mac.port,
            "host_key": mac.host_key, "workdir": mac.workdir, "share": mac.share,
            "description": mac.description, "tags": list(mac.tags),
            # what tells the `remote` util whether `submit` launches or takes a queue ticket
            "exclusive": mac.exclusive,
            "key_var": mac.key_var, "has_key": key_set, "has_host_key": bool(mac.host_key)}


def resolve_machines(names: list[str], catalog: dict[str, MachineConfig],
                     secrets: dict[str, str]) -> tuple[list[dict], dict[str, str], list[str]]:
    """`(metadata, {name: PEM}, warnings)` for a routine's bound machine names, de-duplicated
    in order. A name absent from the catalog is a warning and nothing else; one whose key is
    unset is a warning and still listed, so the util can report the gap, with no key for it.
    """
    meta: list[dict] = []
    keys: dict[str, str] = {}
    warnings: list[str] = []
    for name in dict.fromkeys(names or []):
        mac = catalog.get(name)
        if mac is None:
            warnings.append(f"machine {name!r} is not in the catalog")
            continue
        pem = ""
        if not mac.key_var:
            warnings.append(f"machine {name!r} has no key_var configured (Settings → Machines)")
        else:
            pem = (secrets.get(mac.key_var) or "").strip()
            if not pem:
                warnings.append(
                    f"machine {name!r}: key_var {mac.key_var!r} is not set in Secrets")
        if pem:
            keys[name] = pem
        meta.append(machine_public(mac, key_set=bool(pem), name=name))
    return meta, keys, warnings


def machines_for_routine(names: list[str], catalog: dict[str, MachineConfig], *,
                         secrets: dict[str, str] | None = None) -> tuple[dict[str, str], list[str]]:
    """`(env, warnings)`: the env vars a routine's bindings give its utils — `({}, [])` for no
    bindings, otherwise BOTH vars, so the util sees the binding even where an entry could not
    be fully resolved. `secrets` defaults to the central store.
    """
    if not names:
        return {}, []
    if secrets is None:
        secrets = secret_store.load_secrets()
    meta, keys, warnings = resolve_machines(names, catalog, secrets)
    env = {MACHINES_VAR: json.dumps(meta, separators=(",", ":")),
           MACHINE_KEYS_VAR: json.dumps(keys, separators=(",", ":"))}
    return env, warnings
