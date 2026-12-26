"""A run may revise a library rule and never remove one: every routine that holds the rule would lose it,
so removal is the operator's. The action table is what says so.
"""

from rsched.core.actionkinds import KINDS


def test_no_action_kind_removes_a_rule():
    assert "write_rule" in KINDS
    assert [kind for kind in KINDS if "rule" in kind] == ["read_rule", "write_rule"]
