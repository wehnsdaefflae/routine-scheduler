"""In the image, the environment the daemon runs from belongs to a user no run works as, and the
entrypoint still brings it to the checkout's lockfile at every start. Read as files, and the
entrypoint run with stand-ins for the programs it calls."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from pathlib import Path

import yaml

from dockerfiles import stages_of

REPO = Path(__file__).resolve().parents[2]
ENGINE = REPO / "Dockerfile"
ENTRYPOINT = REPO / "deploy" / "docker-entrypoint.sh"
VENV, CACHE, OWNER = "/opt/rsched-venv", "/var/cache/rsched-uv", "rsched-venv"


def _steps() -> list[str]:
    return [step.strip() for keyword, args in stages_of(ENGINE)[-1]["body"] if keyword == "RUN"
            for step in args.split("&&")]


def test_the_last_word_on_the_environments_owner_is_not_the_run_user():
    owners = [step.split() for step in _steps() if step.startswith("chown") and VENV in step]
    assert owners, "nothing in the Dockerfile says who owns the environment"
    assert f"{OWNER}:{OWNER}" in owners[-1] and CACHE in owners[-1], owners[-1]
    installed = max(i for i, step in enumerate(_steps()) if "uv sync" in step)
    handed = max(i for i, step in enumerate(_steps()) if step.startswith("chown") and VENV in step)
    assert installed < handed, "a later install would leave root's files in the environment"


def test_the_run_user_is_never_in_the_environments_group():
    """The group may write it, for the browser-test container alone."""
    gid = re.search(rf"--gid (\d+) {OWNER}$", next(s for s in _steps() if "groupadd --system" in s))
    assert gid
    services = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    given = {name for name, spec in services.items() if gid[1] in map(str, spec.get("group_add", []))}
    assert given == {"uitest"}
    joins = [s for s in [*_steps(), *ENTRYPOINT.read_text(encoding="utf-8").splitlines()]
             if re.search(r"\b(usermod|gpasswd|adduser)\b", s) and OWNER in s]
    assert joins == []


def test_the_image_gives_the_run_user_a_cache_folder_of_its_own():
    """Docker makes a mount point's missing parent root's, and `uitest` runs no entrypoint."""
    steps = _steps()
    made = steps.index('mkdir -p "${HOME}/.cache"')
    assert any(s.startswith('chown -R "${CONTAINER_USER}:" "${HOME}"') for s in steps[made:])


def _start(tmp_path: Path, *args: str) -> list[str]:
    """The programs the entrypoint's end calls for `args`, one line each, in order."""
    text = ENTRYPOINT.read_text(encoding="utf-8")
    tail = text[text.index("# The scheduler's environment, brought"):]
    stub = tmp_path / "bin" / "gosu"
    stub.parent.mkdir()
    stub.write_text(f'#!/bin/sh\necho "$*|$PATH" >> {tmp_path}/calls\n', encoding="utf-8")
    stub.chmod(0o755)
    subprocess.run(["/bin/sh", "-ec", tail, "entrypoint", *args], check=True, timeout=30,
                   env={"PATH": f"{stub.parent}:{os.environ['PATH']}", "user": "alice"})
    return (tmp_path / "calls").read_text(encoding="utf-8").splitlines()


def test_a_start_syncs_as_the_owner_and_runs_the_daemon_as_the_run_user(tmp_path):
    command = yaml.safe_load(next(args for keyword, args in stages_of(ENGINE)[-1]["body"]
                                  if keyword == "CMD"))
    sync, daemon = _start(tmp_path, *command)
    assert sync.startswith(f"{OWNER} env ") and "uv sync --frozen" in sync
    assert f"UV_CACHE_DIR={CACHE}" in sync
    assert daemon.startswith(f"alice rsched daemon|{VENV}/bin:")


def test_another_command_in_the_image_syncs_nothing(tmp_path):
    assert [line.split("|")[0] for line in _start(tmp_path, "bash")] == ["alice bash"]


def test_an_install_from_the_checkout_makes_no_hard_links():
    """The host install's half: a hard-linked package file can be changed through its other name."""
    settings = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert settings["tool"]["uv"]["link-mode"] == "copy"


def test_the_backup_log_writer_imports_nothing_from_the_callers_folder(tmp_path):
    """`python3 -` puts the working directory first on the import path."""
    (tmp_path / "json.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    log = tmp_path / "attempts.jsonl"
    script = f". {REPO}/deploy/backup/attempts.sh; begin_attempt local; end_attempt complete"
    subprocess.run(["bash", "-c", script],
                   cwd=tmp_path, check=True, timeout=30,
                   env={**os.environ, "BACKUP_ATTEMPTS_FILE": str(log)})
    assert '"outcome": "complete"' in log.read_text(encoding="utf-8")
