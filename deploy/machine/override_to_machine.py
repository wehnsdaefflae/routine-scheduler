#!/usr/bin/env python3
"""override_to_machine.py — rewrite a host's docker-compose.override.yml for the machine.

usage:
  override_to_machine.py <path>     print the rewritten file on stdout
  override_to_machine.py --selftest run the built-in checks

Two changes, and no others:

  * the `desktop:` service becomes `machine:`, keeping whatever workspaces it mounted — with no
    such service left in the project, compose refuses the whole override file;
  * what the override gave `rsched` for virtual machines (a `/dev/kvm` device entry, `/dev/net/tun`,
    a `NET_ADMIN` capability) is removed: the engine starts no virtual machine now.

It edits TEXT, not a parsed tree, so comments and anchors survive. It is conservative: when the
file is not the shape it expects it changes nothing, says why on stderr and exits 3, so the
caller stops and you do it by hand. Running it twice is a no-op (exit 0, file unchanged).
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

EXIT_SHAPE = 3

NEW_COMMENT = (
    "    # The machine (2026-12-27): ONE guest for every routine set to run in it,\n"
    "    # each as a Linux user of its own. The workspaces this host mounts for the\n"
    "    # engine are mirrored here at the same paths; the ceiling is the guest plus\n"
    "    # what surrounds it.\n"
)


class Unexpected(Exception):  # noqa: N818 — a refusal to rewrite, not an error condition
    """The file is not a shape this may safely rewrite."""


def _service_span(text: str, name: str) -> tuple[int, int] | None:
    """The [start, end) character span of a two-space-indented service block, comments included."""
    match = re.search(rf"^  {re.escape(name)}:[ \t]*$", text, re.MULTILINE)
    if not match:
        return None
    start = match.start()
    # a comment block directly above the key belongs to it
    head = text[:start].rstrip("\n").split("\n")
    while head and re.match(r"^  #", head[-1]):
        start -= len(head[-1]) + 1
        head.pop()
    rest = text[match.end() :]
    nxt = re.search(r"^(?:  \S|\S)", rest, re.MULTILINE)
    end = match.end() + (nxt.start() if nxt else len(rest))
    return start, end


def _drop_engine_vm_grants(block: str) -> str:
    """Remove /dev/kvm, /dev/net/tun and NET_ADMIN from one service block."""
    out: list[str] = []
    lines = block.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.match(r"^    (devices|cap_add):[ \t]*$", line):
            j = i + 1
            items: list[str] = []
            while j < len(lines) and re.match(r"^      - ", lines[j]):
                items.append(lines[j])
                j += 1
            keep = [
                it
                for it in items
                if not re.match(r"^      - /dev/(kvm|net/tun)[ \t]*$", it)
                and not re.match(r"^      - NET_ADMIN[ \t]*$", it)
            ]
            if not keep:
                # the whole key goes, and the comment block introducing it with it
                while out and re.match(r"^    #", out[-1]):
                    out.pop()
                i = j
                continue
            out.append(line)
            out.extend(keep)
            i = j
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def rewrite(text: str) -> str:
    """The override file as it should read once the machine replaces the desktop."""
    span = _service_span(text, "desktop")
    if span:
        start, end = span
        block = text[start:end]
        if "machine:" in block:
            raise Unexpected("the desktop block already mentions a machine service")
        block = block.replace("  desktop:\n", "  machine:\n", 1)
        block = re.sub(
            r"^    # The agent desktops .*?(?=^    [a-z])",
            NEW_COMMENT,
            block,
            flags=re.MULTILINE | re.DOTALL,
        )
        text = text[:start] + block + text[end:]

    rspan = _service_span(text, "rsched")
    if rspan:
        start, end = rspan
        text = text[:start] + _drop_engine_vm_grants(text[start:end]) + text[end:]
    elif not span:
        raise Unexpected("neither a desktop nor an rsched service in this override")
    return text


SAMPLE = """services:
  rsched:
    volumes: &workspaces
      - type: bind
        source: ${RSCHED_HOME}/git-repos/demo
        target: /home/operator/git-repos/demo
    mem_limit: 5g
    # KVM for runs (2026-11-21, D301(b) -- unblocks D170 phase 1, the per-call micro-VM
    # measurement). Here and not in docker-compose.yml: a devices entry for a device a host lacks
    # stops the container from starting.
    devices:
      - /dev/kvm
  chrome:
    mem_limit: 2g
  desktop:
    volumes: *workspaces
    # The agent desktops (2026-10-07): DESKTOP_MAX_VMS (2) guests of RSCHED_DESKTOP_MEM_MB
    # (2560, set in .env for this box) plus the broker, noVNC and a virtiofsd per share.
    mem_limit: 6g
"""

PLAIN = "services:\n  rsched:\n    mem_limit: 5g\n"

MIXED = (
    "services:\n  rsched:\n    cap_add:\n      - NET_ADMIN\n      - SYS_PTRACE\n"
    "    devices:\n      - /dev/kvm\n      - /dev/fuse\n"
)


def _want(condition: bool, why: str) -> None:
    if not condition:
        raise Unexpected(f"selftest: {why}")


def _selftest() -> None:
    out = rewrite(SAMPLE)
    _want("  machine:\n" in out, "desktop was not renamed")
    _want("  desktop:" not in out, "a desktop service is left")
    _want("volumes: *workspaces" in out, "the workspaces anchor was lost")
    _want("mem_limit: 6g" in out, "the block's own lines were lost")
    _want("/dev/kvm" not in out, "the engine kept its kvm device")
    _want("devices:" not in out, "an empty devices key is left")
    _want("D301(b)" not in out, "the comment introducing devices should go with it")
    _want("mem_limit: 5g" in out and "chrome" in out, "an untouched service changed")
    _want("The agent desktops" not in out, "the desktop comment survived")
    _want(rewrite(out) == out, "not idempotent")

    _want(rewrite(PLAIN) == PLAIN, "a file with nothing to change was changed")

    got = rewrite(MIXED)
    _want("SYS_PTRACE" in got and "NET_ADMIN" not in got, "cap_add filtering is wrong")
    _want("/dev/fuse" in got and "/dev/kvm" not in got, "devices filtering is wrong")
    print("selftest ok")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: override_to_machine.py <path> | --selftest", file=sys.stderr)
        return 2
    if argv[1] == "--selftest":
        _selftest()
        return 0
    path = Path(argv[1])
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    try:
        sys.stdout.write(rewrite(path.read_text()))
    except Unexpected as exc:
        print(f"cannot rewrite {path} safely: {exc} — do it by hand", file=sys.stderr)
        return EXIT_SHAPE
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
