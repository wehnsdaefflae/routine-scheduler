"""The setup rows about what a routine's scripts take of the scheduler's own code."""

from rsched.config import RoutineConfig
from rsched.setup.routine import script_nodes


def test_a_script_past_the_api_gets_a_fix_and_a_declared_one_only_a_mention(tmp_path):
    """Undeclared internals are a note with the way out; `uses: scheduler-source` is shown as the
    exception it is; a script that uses the API as declared, or none of this, has no row."""
    (tmp_path / "scripts").mkdir()
    internal = "from rsched.config.base import DEFAULT_RULES\n"
    for name, uses, body in (("audit", "", internal),
                             ("candidate", "uses: scheduler-source\n", internal),
                             ("proper", "uses: rsched-api\n", "from rsched.api import TASK\n"),
                             ("plain", "", "import json\n")):
        (tmp_path / "scripts" / f"{name}.py").write_text(
            f'"""{name} — t.\n\n{uses}"""\n{body}', encoding="utf-8")
    rows = {row["id"]: row for row in script_nodes(RoutineConfig(slug="r", dir=tmp_path))}
    assert set(rows) == {"script:audit", "script:candidate"}
    assert {row["severity"] for row in rows.values()} == {"note"}
    assert "`rsched.api` offers DEFAULT_RULES" in rows["script:audit"]["why"]
    assert rows["script:audit"]["fix"] == {"kind": "use_api", "name": "audit",
                                          "expected": "uses: rsched-api"}
    assert not rows["script:candidate"].get("fix")
