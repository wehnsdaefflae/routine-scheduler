"""The credential a URL carries in front of its host: `scheme://user:password@host`, or a bare
token there. A variable's name does not say it is present (`HTTPS_PROXY`, `DATABASE_URL`), so
the value is what tells.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

#: Everything between a URL's scheme and the host. It ends at the last `@` before the path; a
#: password with an unescaped `/`, `?` or `#` reaches past that, and what tells it from a port is
#: that it is no number. A bracket opens an IPv6 host, never a user name.
_USERINFO = re.compile(
    r"(?P<scheme>\b[a-z][a-z0-9+.-]*://)"
    r"(?P<userinfo>[^\s/?#]*|[^\s/?#@:\[]*:(?!\d*[/?#])[^\s@]*)@", re.IGNORECASE)

#: Schemes whose lone userinfo word is a user NAME: the server asks for the password apart. On any
#: other scheme it may be a token (`https://<token>@host`, `nats://<token>@host`), and is taken for
#: one.
_NAME_ALONE = frozenset({
    "postgres", "postgresql", "mysql", "mariadb", "mongodb", "mssql", "oracle", "cockroachdb",
    "ssh", "sftp", "scp", "rsync", "ftp", "ftps", "smb", "ldap", "ldaps", "smtp", "smtps",
    "imap", "imaps", "svn"})


def without_userinfo(value: str) -> str:
    """`value` with what stands before the host removed from every URL in it."""
    return _USERINFO.sub(lambda m: m["scheme"], value)


def _scheme(written: str) -> str:
    """The protocol a matched `scheme://` names: `postgresql+psycopg://` is `postgresql`, and
    `git+ssh://` or `svn+ssh://` is `ssh`.
    """
    first, *rest = written.removesuffix("://").lower().split("+")
    return "ssh" if "ssh" in rest else first


def passwords(value: str) -> list[str]:
    """Each URL's password, or the token standing alone in its place, as it is written and as a
    program decodes it. A user name is no secret: redacted, it would blank an ordinary word.
    """
    found: dict[str, None] = {}
    for m in _USERINFO.finditer(value):
        user, colon, password = m["userinfo"].partition(":")
        if not colon and _scheme(m["scheme"]) in _NAME_ALONE:
            continue
        written = password if colon else user
        found |= dict.fromkeys((written, unquote(written)))
    return [word for word in found if word]
