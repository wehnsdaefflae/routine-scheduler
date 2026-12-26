"""A library of permission sets for the grant tests, and the sets they grant from."""

from __future__ import annotations

from pathlib import Path


def permission_library(tmp_path: Path, permissions: dict[str, str]) -> Path:
    """A permissions home holding `permissions`, slug to text."""
    home = tmp_path / "library" / "permissions"
    home.mkdir(parents=True, exist_ok=True)
    for slug, text in permissions.items():
        (home / f"{slug}.md").write_text(text, encoding="utf-8")
    return home


AUTHORING = """---
tags: [tool-use, utils, authoring]
requires:
  actions: [write_util]
---
# permission: util authoring — create and revise utils
body
"""


COMMUNICATION = """---
tags: [communication, policy, notification]
requires:
  utils: [discord]
---
# permission: discord messaging — reach a person on Discord
body
"""


REVISION = """---
tags: [tool-use, utils, authoring]
requires:
  actions: [revise_util]
---
# permission: util revision — change an existing util
body
"""


SIGNAL_DOC = """---
tags: [communication, messaging, outbound]
requires:
  utils: [signal]
---
# permission: signal messaging
body
"""


# The names these builders had; an importer still using one moves to the name on the right.
_lib = permission_library
