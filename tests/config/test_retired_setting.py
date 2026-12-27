"""The boot migration that takes the retired `screen_claims` key out of every `routine.yaml`."""

from __future__ import annotations

import pytest

from rsched.config import changelog, load_routine
from rsched.config.retired_setting import migrate_retired_setting
from rsched.core.paths import read_jsonl
from rsched.git import libgit


@pytest.mark.parametrize("value", ["true", "false"])
def test_the_key_goes_and_the_rest_of_the_file_stays_as_written(make_routine, value):
    """The key fails `rsched validate`; the comments and the order around it are the owner's."""
    d = make_routine(slug="holds-it")
    path = d / "routine.yaml"
    original = "# mine\n" + path.read_text(encoding="utf-8")
    first, rest = original.split("\n", 1)
    path.write_text(f"{first}\nscreen_claims: {value}\n{rest}", encoding="utf-8")
    libgit.commit(d, "the key is set", routines_home=None)
    assert any("screen_claims: unknown routine.yaml key" in p for p in load_routine(d)[1])

    assert migrate_retired_setting(d.parent) == ["holds-it"]
    assert path.read_text(encoding="utf-8") == original
    assert not any("screen_claims" in p for p in load_routine(d)[1])
    assert libgit.git(d, "status", "--porcelain", "routine.yaml").stdout == ""
    [row] = read_jsonl(changelog.path(d.parent))
    assert row["changes"] == {"screen_claims": {"from": value == "true", "to": None}}
    assert migrate_retired_setting(d.parent) == []          # a second boot finds nothing


def test_one_unreadable_file_stops_neither_the_others_nor_the_boot(make_routine):
    d = make_routine(slug="holds-it")
    bad = d.parent / "a-bad-one"
    (bad / "routine.yaml").mkdir(parents=True)
    with (d / "routine.yaml").open("a", encoding="utf-8") as f:
        f.write("screen_claims: true")                      # and with no newline at the end
    assert migrate_retired_setting(d.parent) == ["holds-it"]
    assert "screen_claims" not in (d / "routine.yaml").read_text(encoding="utf-8")
