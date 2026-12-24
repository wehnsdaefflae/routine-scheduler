"""A catalog machine's pinned host key as `known_hosts` lines.

One normalisation for every SSH client the scheduler itself starts (the password login, the
sshfs mount); the `remote` util carries the same rule as `hostkey_lines`, since it runs
without this package.
"""

from __future__ import annotations


def known_hosts_lines(host: str, port: int, host_key: str) -> list[str]:
    """`host_key` as known_hosts lines for host:port (a non-default port is keyed
    `[host]:port`, as ssh expects).

    Accepts what an operator pastes: `ssh-keyscan` output (`host type key`), a `.pub` line
    (`type key comment`) or a bare `type key`. The key TYPE token anchors the parse — taking
    the last two tokens would pin `key comment` for a `.pub` paste, and every connection
    would then refuse.
    """
    entry = host if int(port) == 22 else f"[{host}]:{port}"
    out = []
    for line in host_key.splitlines():
        parts = line.split()
        idx = next((i for i, tok in enumerate(parts)
                    if tok.startswith(("ssh-", "ecdsa-", "sk-"))), None)
        if idx is not None and len(parts) > idx + 1:
            out.append(f"{entry} {parts[idx]} {parts[idx + 1]}")
    return out
