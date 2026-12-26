"""`gu list` prints every real util of the library and only those: neither residue beside the utils nor
one oddly written header costs the listing."""

import os
import subprocess
import sys

from rsched.utils import library


def _listing(home) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(home / "gu"), "list"], capture_output=True,
                          text=True, timeout=30, check=False,
                          env={**os.environ, "GLOBAL_UTILS_HOME": str(home)})


def _library(tmp_path):
    home = tmp_path / "utils-home"
    library.ensure_library(home)
    library.write_util_file(home, "adder", '"""adder — add two integers. usage: gu adder A B"""\n')
    return home


def test_dispatcher_list_skips_non_util_entries(tmp_path):
    """`gu list` shows only real utils, never __pycache__, removal residue or stray files."""
    home = _library(tmp_path)
    (home / "utils" / "__pycache__").mkdir()
    (home / "utils" / ".ghost.removing.123").mkdir()
    (home / "utils" / "stray.txt").write_text("junk", encoding="utf-8")
    r = _listing(home)
    assert r.returncode == 0
    assert "adder" in r.stdout
    assert "__pycache__" not in r.stdout and "removing" not in r.stdout
    assert "stray" not in r.stdout


def test_dispatcher_list_survives_an_oddly_written_util(tmp_path):
    """A docstring that opens on a blank line, or a source that is not UTF-8, is listed like any
    other."""
    home = _library(tmp_path)
    for name, body in (("blank", b'"""   \n"""\n'), ("latin", b'"""caf\xe9 \xe9t\xe9."""\n')):
        (home / "utils" / name).mkdir()
        (home / "utils" / name / "main.py").write_bytes(body)
    r = _listing(home)
    assert r.returncode == 0, r.stderr
    assert "adder — " in r.stdout and "blank — " in r.stdout and "latin — " in r.stdout
