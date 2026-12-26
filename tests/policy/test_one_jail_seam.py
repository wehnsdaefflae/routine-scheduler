"""A routine's code starts through ONE seam, `process.run_jailed`: a second launcher would have neither
the process group, nor the bounded capture, nor the redaction, and a grandchild would outlive its
timeout. Whoever composes a jail therefore starts no process itself, and a captured stream is read back
through the capped reader alone."""

from __future__ import annotations

import ast

from tree_index import SRC, Parsed, over

LAUNCHERS = ("run", "Popen", "call", "check_call", "check_output")

#: Every module that starts a process by any of Python's ways, and what it starts. None but the seam
#: starts a routine's code outside the jail's own machinery; a new row says what it launches.
STARTS_A_PROCESS = {
    "execution/process.py": "the seam",
    "core/procgroup.py": "the backstop that ends a process group",
    "daemon/runner.py": "the engine",
    "git/libgit.py": "git",
    "connections/github.py": "gh",
    "machines/access.py": "ssh, to install a key",
    "machines/mounts.py": "sshfs and its unmount",
    "sandbox/landlock.py": "the command, inside the jail it has just closed",
    "sandbox/microvm/launch.py": "the micro-VM and its helpers",
    "sandbox/microvm/guest.py": "the command, inside the guest",
    "scheduling/gates/prepare.py": "a run gate, as the jail command it has just composed",
    "scheduling/gates/kit/kit_local.py": "git, inside a gate's jail",
}


def _named(node: ast.AST, owner: str, names: tuple[str, ...]) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in names and getattr(node.func.value, "id", "") == owner)


def _launches_in(module: Parsed) -> bool:
    return any(_named(n, "subprocess", LAUNCHERS) for n in module.nodes)


@over(SRC)
def _launches(module: Parsed) -> bool:
    return _launches_in(module)


@over(SRC)
def _starts_a_process(module: Parsed) -> bool:
    """`subprocess`, asyncio's launchers, and the `os` calls that execute a program; a name imported
    out of its module counts as a launch, since the call no longer shows where it came from."""
    imported = {(n.module, a.name) for n in module.nodes if isinstance(n, ast.ImportFrom)
                for a in n.names}
    return (_launches_in(module)
            or any(owner == "subprocess" and name in LAUNCHERS for owner, name in imported)
            or any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and (n.func.attr.startswith("create_subprocess_")
                        or (getattr(n.func.value, "id", "") == "os" and n.func.attr.startswith(
                            ("exec", "spawn", "posix_spawn", "system", "popen"))))
                   for n in module.nodes))


@over(SRC)
def _composes_a_jail(module: Parsed) -> bool:
    return any(_named(n, "sandbox", ("wrap",)) for n in module.nodes)


@over(SRC)
def _runs_jailed(module: Parsed) -> bool:
    return any(_named(n, "process", ("run_jailed",)) for n in module.nodes)


@over(SRC)
def _opens_a_spool(module: Parsed) -> bool:
    return any(_named(n, "tempfile", ("TemporaryFile",)) for n in module.nodes)


@over(SRC)
def _whole_reads(module: Parsed) -> list[int]:
    """The lines where a name bound to a capture spool is read without a size."""
    spools = {item.optional_vars.id for n in module.nodes if isinstance(n, ast.With)
              for item in n.items if _named(item.context_expr, "tempfile", ("TemporaryFile",))
              and isinstance(item.optional_vars, ast.Name)}
    return [n.lineno for n in module.nodes
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "read" and not n.args and not n.keywords
            and getattr(n.func.value, "id", "") in spools]


def test_whoever_composes_a_jail_starts_no_process_itself():
    composers = {path for path, yes in _composes_a_jail().items() if yes}
    assert {p.name for p in composers} >= {"utils_run.py", "shellrun.py", "scripts.py"}
    assert not [p.name for p in composers if _launches()[p]]
    assert not [p.name for p in composers if not _runs_jailed()[p] and p.name != "prepare.py"]


def test_every_module_that_starts_a_process_is_listed_with_what_it_starts():
    found = {path.relative_to(SRC).as_posix() for path, yes in _starts_a_process().items() if yes}
    assert found == set(STARTS_A_PROCESS)


def test_one_module_of_the_execution_package_starts_a_process():
    assert [p.name for p, yes in _launches().items() if yes and p.parent.name == "execution"] \
        == ["process.py"]


def test_one_module_opens_a_capture_spool_and_none_reads_one_whole():
    """`read()` without a size puts a runaway command's whole output into the daemon's memory."""
    assert [p.name for p, yes in _opens_a_spool().items() if yes] == ["process.py"]
    assert not {p.name: lines for p, lines in _whole_reads().items() if lines}
