"""The container entrypoint makes the directory the micro-VM launcher keeps its calls in: a bind mount
leaves its parent root-owned there, so without that line every selected call falls back to the jail."""

from pathlib import Path

from rsched.sandbox.microvm import microvm


def test_the_container_entrypoint_makes_the_work_root_the_launcher_uses():
    entry = Path(__file__).resolve().parents[2] / "deploy" / "docker-entrypoint.sh"
    assert f'"/home/mark/{microvm.WORK_ROOT}"' in entry.read_text(encoding="utf-8")
