"""Editing and removing what the library holds, from the console: the same gates a run's write passes,
and nothing the engine reads by name may be deleted.
"""

from __future__ import annotations

import pytest

PERMISSION = """---
tags: [a, b, c]
effect:
  with: post to a Discord channel as your linked account
  without: cannot reach Discord at all
  when: the task needs to reach a person there
requires:
  utils: [discord]
---
# permission: discord messaging
body
more lines here
"""


@pytest.fixture
def library(api_client):
    """(client, a function that files a document in the library and returns its path)."""
    client, tmp = api_client

    def file(path: str, text: str):
        target = tmp / "library" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    return client, file


def _util(name: str, body: str = 'print("ok")') -> str:
    return (f'"""{name} — a test util.\n\nusage: gu {name}\ntags: test\nnet: none\nfs: none\n'
            f'"""\n{body}\n')


def test_a_util_whose_header_breaks_the_standard_is_not_written(api_client):
    client, tmp = api_client
    r = client.put("/api/library/utils/x", json={"content": (
        '"""x — no tags here.\n\nusage: gu x\n"""\nimport os\nk = os.environ["SOME_API_KEY"]\n')})
    assert r.status_code == 422
    assert "tags" in r.json()["detail"] and "SOME_API_KEY" in r.json()["detail"]
    assert not (tmp / "library" / "utils" / "x").exists()
    assert client.put("/api/library/utils/Fresh.Util",       # a name no util can have
                      json={"content": _util("Fresh.Util")}).status_code == 400


def test_a_util_that_fails_its_selftest_leaves_the_library_as_it_was(library, monkeypatch):
    """Every caller of `gu` would run the broken text until somebody noticed."""
    client, file = library
    monkeypatch.setattr("rsched.execution.utils_run.selftest", lambda *_a, **_k: (False, "exit 3"))
    source = file("utils/x/main.py", _util("x"))
    r = client.put("/api/library/utils/x", json={"content": _util("x", "raise SystemExit(3)")})
    assert r.status_code == 422 and "exit 3" in r.json()["detail"]
    assert source.read_text(encoding="utf-8") == _util("x")
    assert client.put("/api/library/utils/fresh",
                      json={"content": _util("fresh")}).status_code == 422
    assert not (source.parent.parent / "fresh").exists()


@pytest.mark.parametrize(("path", "route"), [
    ("workflows/doomed.py", "/api/workflows/doomed"),
    ("rules/doomed.md", "/api/library/rules/doomed"),
    ("utils/doomed/main.py", "/api/library/utils/doomed"),
])
def test_a_document_is_deleted_once(library, path, route):
    client, file = library
    target = file(path, _util("doomed"))
    assert client.delete(route).status_code == 200
    assert not target.exists()
    assert client.delete(route).status_code == 404


@pytest.mark.parametrize(("path", "route", "reason"), [
    # every conversation is made from it, by name
    ("workflows/converse.py", "/api/workflows/converse", "conversation"),
    # what a grant means to a run
    ("permissions/keepme.md", "/api/library/permissions/keepme", "cannot be deleted"),
])
def test_what_the_engine_reads_by_name_cannot_be_deleted(library, path, route, reason):
    client, file = library
    target = file(path, "META = {}\n")
    r = client.delete(route)
    assert r.status_code == 400 and reason in r.json()["detail"]
    assert target.exists()


def test_a_permissions_requirements_are_edited_apart_from_its_text(library):
    """The panel sends `requires` beside the document, and it wins over the frontmatter; the linter
    still judges the result. How far a person confirms is the routine's policy, never this."""
    client, file = library
    file("permissions/messaging-discord.md", PERMISSION)
    route = "/api/library/permissions/messaging-discord"
    served = client.get(route).json()
    assert served["requires"] == {"utils": ["discord"]}
    both = {"utils": ["discord", "zulip"]}
    assert client.put(route, json={"content": served["content"],
                                   "requires": both}).status_code == 200
    served = client.get(route).json()
    assert served["requires"] == both
    assert "# permission: discord messaging\nbody\nmore lines here" in served["content"]
    assert client.put(route, json={"content": served["content"],
                                   "requires": {"confirm": "never"}}).status_code == 422
