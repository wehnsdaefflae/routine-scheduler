"""What every jailed subprocess's environment carries whatever it declares: where uv may put a
MANAGED PYTHON (a default), and Playwright's browser collection switched off (forced)."""

from pathlib import Path

from rsched.execution import childenv
from rsched.utils import library

UTIL = (
    "# /// script\n# dependencies = []\n# ///\n"
    '"""plainish — fixture util declaring nothing.\n\n'
    "usage:\n  gu plainish list [--json]\n"
    "calls: (none)\nsecrets: (none)\ntags: t\nnet: none\nfs: none\n"
    '"""\nprint("ok")\n'
)


def test_the_managed_python_root_is_under_the_writable_cache():
    """`.cache` is the one jail-RW toolchain root the daemon user owns. The XDG default
    (`.local/share/uv/python`) is the unwritable one R3631 died on."""
    home = Path("/home/someone")
    assert childenv.uv_python_dir(home) == "/home/someone/.cache/uv/python"
    assert ".local/share" not in childenv.uv_python_dir(home)


def test_a_value_already_set_wins():
    """A DEFAULT, never an override: the operator or a test may put the toolchain elsewhere."""
    kept = childenv.with_uv_default({"UV_PYTHON_INSTALL_DIR": "/opt/pythons"})
    assert kept["UV_PYTHON_INSTALL_DIR"] == "/opt/pythons"
    # an EMPTY value is not a choice — it would leave uv on its unwritable default
    filled = childenv.with_uv_default({"UV_PYTHON_INSTALL_DIR": "", "HOME": "/home/someone"})
    assert filled["UV_PYTHON_INSTALL_DIR"] == "/home/someone/.cache/uv/python"


def test_the_default_follows_the_env_s_own_home():
    """A jailed child's HOME is the one its policy gave it; the toolchain root must land inside
    THAT home, not the daemon's."""
    out = childenv.with_uv_default({"HOME": "/home/jailed", "PATH": "/usr/bin"})
    assert out["UV_PYTHON_INSTALL_DIR"] == "/home/jailed/.cache/uv/python"
    assert out["PATH"] == "/usr/bin"          # nothing else is touched


def test_every_util_subprocess_inherits_it(tmp_path, monkeypatch):
    """The seam, not the helper: `childenv.util_env` composes every util's environment."""
    library.ensure_library(tmp_path)
    library.write_util_file(tmp_path, "plainish", UTIL)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    env = childenv.util_env(tmp_path, "plainish", args=["list"])
    assert env["UV_PYTHON_INSTALL_DIR"].endswith("/.cache/uv/python")


def test_the_scripts_venv_build_uses_the_same_default():
    """The per-routine scripts venv is the OTHER uv call site — `uv venv` / `uv pip install` in
    `scriptenv.ensure_env`, which starts from this process's environment rather than a scoped
    one. Both runners must agree, or a script gets a toolchain a util does not."""
    source = Path("src/rsched/execution/scriptenv.py").read_text()
    assert "childenv.build_environ()" in source
    assert "env=dict(os.environ)" not in source
    assert childenv.build_environ()["UV_PYTHON_INSTALL_DIR"].endswith("/.cache/uv/python")


def test_with_gc_off_forces_the_switch_over_a_callers_value() -> None:
    """A caller's own `0` loses: inside a jail the collection's verdict is always wrong."""
    env = childenv.with_browser_gc_off({"PATH": "/bin", childenv.BROWSER_GC_SWITCH: "0"})
    assert env == {"PATH": "/bin", childenv.BROWSER_GC_SWITCH: "1"}


def test_scoped_env_carries_the_switch(monkeypatch) -> None:
    """The one env builder behind util, script, shell and gate calls hands the switch on."""
    monkeypatch.delenv(childenv.BROWSER_GC_SWITCH, raising=False)
    monkeypatch.setattr("rsched.secrets.store.load_secrets", dict)
    assert childenv.scoped_env(set())[childenv.BROWSER_GC_SWITCH] == "1"
