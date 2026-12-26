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


def without_userinfo(value: str) -> str:
    """`value` with what stands before the host removed from every URL in it."""
    return _USERINFO.sub(lambda m: m["scheme"], value)


def passwords(value: str) -> list[str]:
    """Each URL's password, or the token standing alone in its place, as it is written and as a
    program decodes it.
    """
    found: dict[str, None] = {}
    for m in _USERINFO.finditer(value):
        user, colon, password = m["userinfo"].partition(":")
        written = password if colon else user
        found |= dict.fromkeys((written, unquote(written)))
    return [word for word in found if word]
