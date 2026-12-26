"""Every command reads the server config through one seam, `cli/instance.py`: the suite's fixture
patches that seam, and a command that loaded the config another way would answer about the
production instance from inside a test. `run` may load the file `engine-run` was handed, with a
path and never the default.
"""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over


@over(SRC)
def _bare_load(module: Parsed) -> bool:
    return "/cli/" in module.rel and any(
        isinstance(node, ast.Call) and not node.args
        and getattr(node.func, "id", getattr(node.func, "attr", "")) == "load_server_config"
        for node in module.nodes)


def test_only_the_instance_module_loads_the_default_config():
    assert {path.name for path, bare in _bare_load().items() if bare} == {"instance.py"}
