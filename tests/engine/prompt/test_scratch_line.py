"""The CAPABILITIES line that names a run's scratch folder: who is told, and who is not."""

from types import SimpleNamespace

from rsched.core import scratch
from rsched.engine.prompt import capabilities


def _ctx(isolation: str = "jail") -> SimpleNamespace:
    return SimpleNamespace(routine=SimpleNamespace(isolation=isolation))


def test_only_a_run_whose_commands_are_on_the_host_is_told_the_folder(tmp_path):
    """A run with no command kind has nothing to put there, a command in the virtual machine has
    the machine's own /tmp, and a line about a folder the run cannot use costs every turn."""
    line = capabilities._scratch_line
    assert line(_ctx(), {"shell"}) == ""                      # no run behind it: no folder
    with scratch.entered(tmp_path / "routine", "r1") as made:
        told = line(_ctx(), {"read_file", "util"})
        assert str(made) in told and "$TMPDIR" in told and "not kept" in told
        assert line(_ctx(), {"read_file", "finish"}) == ""
        assert line(_ctx("vm"), {"shell", "util", "script"}) == ""
