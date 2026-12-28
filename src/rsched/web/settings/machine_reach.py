"""What a network rule of the virtual machine means, worked out before it is saved: every entry
judged as it is typed, and what a routine's commands can and cannot reach under the rule.

Nothing is looked up. Whether a host name falls inside a listed range depends on an address only the
machine's broker resolves, so such a case is reported as undecided, never as reachable or not.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Literal
from urllib.parse import urlsplit

from rsched.config.machine_network import NetworkMode, canonical_entry
from rsched.config.models import EndpointConfig

Kind = Literal["", "address", "range", "host"]
Verdict = Literal["reachable", "unreachable", "undecided"]

NO_IPV6 = "the machine has no IPv6, so this entry changes nothing"
LOOPBACK = ("this address means the computer that uses it, so in the machine it names the machine "
            "itself")


@dataclass(frozen=True)
class Row:
    """One entry as typed (`text`) and as it would be saved (`entry`, "" when it cannot be).
    `why` says what is wrong with it, `warning` why a correct one does less than it seems to.
    """

    text: str
    entry: str = ""
    kind: Kind = ""
    why: str = ""
    warning: str = ""


def judge(texts: Iterable[str]) -> list[Row]:
    """Every entry judged by the loader's own reading, a second spelling of one refused too."""
    rows: list[Row] = []
    seen: set[str] = set()
    for text in texts:
        row = _judge_one(text)
        if row.entry and row.entry in seen:
            row = Row(text, why=f"{row.entry} is listed already")
        seen.add(row.entry)
        rows.append(row)
    return rows


def _judge_one(text: str) -> Row:
    if not text.strip():
        return Row(text, why="write an address, a range or a host name")
    try:
        entry = canonical_entry(text.strip())
    except ValueError as exc:
        return Row(text, why=str(exc))
    network = _network(entry)
    if network is None:
        return Row(text, entry, "host", warning=LOOPBACK if entry == "localhost" else "")
    kind: Kind = "range" if "/" in entry else "address"
    warning = NO_IPV6 if network.version != 4 else LOOPBACK if network.is_loopback else ""
    return Row(text, entry, kind, warning=warning)


def _network(entry: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """An address or range entry as a network; None for a host name."""
    try:
        return ipaddress.ip_network(entry)
    except ValueError:
        return None


def model_gateways(endpoints: Mapping[str, EndpointConfig]) -> list[dict]:
    """Where commands reach the models: each endpoint's host, once, as an entry ready to add. The
    endpoints behind a routing gateway come first.
    """
    found: dict[str, dict] = {}
    for name, endpoint in sorted(endpoints.items(), key=lambda kv: (not kv[1].gateway, kv[0])):
        try:
            host = urlsplit(endpoint.base_url).hostname or ""
        except ValueError:
            continue
        row = _judge_one(host)
        if row.entry:
            found.setdefault(row.entry, {"name": name, "entry": row.entry,
                                         "warning": row.warning})
    return list(found.values())


def reach(mode: NetworkMode, entries: Iterable[str], gateways: Iterable[dict]) -> dict:
    """What the rule opens and closes. `effective` are the entries that do something, `nothing` and
    `everything` the two extremes, and `gateways` each model gateway with its verdict.
    """
    effective = [entry for entry in entries if not _judge_one(entry).warning]
    whole = any((net := _network(entry)) is not None and net.prefixlen == 0
                for entry in effective)
    listed_is_open = mode == "allow"
    return {"mode": mode, "effective": effective,
            "nothing": whole if not listed_is_open else not effective,
            "everything": whole if listed_is_open else not effective,
            "gateways": [{**gateway, "verdict": _verdict(gateway, effective, listed_is_open)}
                         for gateway in gateways]}


def _verdict(gateway: dict, effective: list[str], listed_is_open: bool) -> Verdict:
    """Whether the rule lets commands reach one gateway."""
    if gateway["warning"]:
        return "unreachable"
    covered = _covers(effective, gateway["entry"])
    if covered is None:
        return "undecided"
    return "reachable" if covered == listed_is_open else "unreachable"


def _covers(entries: list[str], target: str) -> bool | None:
    """Whether one of `entries` is or holds `target`; None when that takes a name's address."""
    if target in entries:
        return True
    there = _network(target)
    unknown = False
    for entry in entries:
        here = _network(entry)
        if here is None or there is None:
            # a name and an address may be the same place, and so may two names
            unknown = True
        elif here.version == there.version and here.supernet_of(there):  # type: ignore[arg-type]
            return True
        if here is not None and here.prefixlen == 0:
            return True
    return None if unknown else False


def as_rows(rows: Iterable[Row], notes: Mapping[str, str]) -> list[dict]:
    """The rows as the console reads them, each with the operator's note on it."""
    return [{**asdict(row), "note": notes.get(row.entry, "")} for row in rows]
