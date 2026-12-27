"""What one host adds to the tracked deploy files — its two homes and its account, its workspaces and
what a backup carries of them — stays in untracked files, and the tracked ones resolve with and without them.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from compose_files import COMPOSE, DEFAULT_ENV, INSTANCE_ENV, REPO, binds, resolved
from deploy_state_builders import (
    DEPLOY,
    INSTANCE_PATHS,
    archive_files,
    instance_home,
    run_bundle,
    script_env,
)
from dockerfiles import stages_of

DOCKERFILES = [REPO / "Dockerfile", DEPLOY / "Dockerfile.chrome", DEPLOY / "Dockerfile.desktop"]


def test_the_deploy_tree_names_no_persons_home():
    """`/home/operator` is the neutral default; every other home is a setting of its host."""
    tracked = subprocess.run(["git", "ls-files", "-z", "deploy", "Dockerfile", "*compose*.yml"],
                             cwd=REPO, capture_output=True, check=True).stdout.decode().split("\0")
    named = [f"{rel}: {home}" for rel in filter(None, tracked) if (REPO / rel).is_file()
             for home in re.findall(r"/home/(?!operator\b)[A-Za-z]\w*",
                                    (REPO / rel).read_text(encoding="utf-8"))]
    assert not named


@pytest.mark.parametrize(("env", "host", "container"), [
    (DEFAULT_ENV, "/home/alice", "/home/operator"),
    (INSTANCE_ENV, "/srv/data", "/home/alice")])
def test_the_two_homes_reach_every_bind_the_environment_and_the_images(env, host, container):
    """The host side and the container side are two settings, and each has one source."""
    services = resolved(env)["services"]
    for spec in services.values():
        for bind in binds(spec):
            source, target = bind["source"], bind["target"]
            assert source.startswith(host + "/") == target.startswith(container + "/"), bind
            assert source == target or source.startswith(host + "/"), bind
        if "HOME" in spec.get("environment", {}):
            assert spec["environment"]["HOME"] == container
    built = {name for name, spec in services.items() if spec.get("build", {}).get("args")}
    assert built == {"rsched", "chrome", "desktop"}
    assert {services[name]["build"]["args"]["CONTAINER_HOME"] for name in built} == {container}


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.name)
def test_an_image_makes_its_user_at_the_home_it_was_built_for(dockerfile):
    """`gosu` and systemd take a user's home from /etc/passwd, so the account carries it."""
    text = dockerfile.read_text(encoding="utf-8")
    accounts = re.findall(r"useradd -m .*", text)
    assert accounts and all('-d "${CONTAINER_HOME}"' in line for line in accounts)
    assert text.count("ARG CONTAINER_HOME=/home/operator\n") == len(accounts)
    assert "ENV HOME=${CONTAINER_HOME}" in text


@pytest.mark.parametrize(("env", "account"), [(DEFAULT_ENV, "operator"), (INSTANCE_ENV, "alice")])
def test_the_account_reaches_the_images_and_no_containers_settings(env, account):
    """A container's own settings stay as they are when the account gets a name: only a build has it."""
    services = resolved(env)["services"]
    built = [spec["build"]["args"] for spec in services.values() if spec.get("build", {}).get("args")]
    assert [args["CONTAINER_USER"] for args in built] == [account] * 3
    renamed = resolved({**env, "RSCHED_CONTAINER_USER": "somebody"})["services"]
    for name, spec in services.items():
        assert {k: v for k, v in spec.items() if k != "build"} == \
            {k: v for k, v in renamed[name].items() if k != "build"}


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.name)
def test_an_image_makes_the_account_it_was_built_for_and_writes_its_name_down(dockerfile):
    """Debian has a system group `operator`, so making a group of the default's name fails: the
    existing one takes the instance's gid."""
    steps = [args for stage in stages_of(dockerfile) for keyword, args in stage["body"]
             if keyword == "RUN" and "useradd -m" in args]
    assert steps
    for step in steps:
        group, user, name = (part.strip() for part in step.split("&&")[:3])
        assert group == ('{ groupmod -g "${GID}" "${CONTAINER_USER}" || '
                         'groupadd -g "${GID}" "${CONTAINER_USER}" || true; } 2>/dev/null')
        assert user.endswith(' -s /bin/bash "${CONTAINER_USER}"')
        assert name == 'echo "${CONTAINER_USER}" > /etc/rsched-user'
    assert dockerfile.read_text(encoding="utf-8").count("ARG CONTAINER_USER=operator\n") == len(steps)


def test_the_guest_runs_its_session_and_its_one_root_action_as_the_images_account():
    """Its units and sudo rule are files, so the build writes the name into them."""
    [step] = [args for stage in stages_of(DEPLOY / "Dockerfile.desktop")
              for keyword, args in stage["body"] if keyword == "RUN" and "sudoers.d" in args]
    assert "printf '[Service]\\nUser=%s\\n' \"${CONTAINER_USER}\"" in step
    assert "printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/desktop-mount\\n' \"${CONTAINER_USER}\"" in step
    unit = (DEPLOY / "desktop-guest/system/desktop.service").read_text(encoding="utf-8")
    assert not re.search(r"^(User|Group)=", unit, re.MULTILINE)


def test_every_script_of_an_image_reads_the_account_from_the_image():
    """The name is a setting, so one written into a script holds on the host that wrote it alone."""
    scripts = [*DEPLOY.glob("*entrypoint.sh"), DEPLOY / "microvm/net-setup.sh",
               DEPLOY / "desktop-guest/desktop-mount.sh", DEPLOY / "desktop-guest/desktop-home-init.sh"]
    assert len(scripts) == 6
    named = re.compile(r"\b(?:gosu|passwd|-user|mode tap user|usermod -aG \S+|install -d -o)\s+(\S+)")
    for script in scripts:
        text = script.read_text(encoding="utf-8")
        code = "\n".join(line.split(" #")[0] for line in text.splitlines()
                         if not line.lstrip().startswith("#"))
        assert 'user="$(cat /etc/rsched-user)"' in code, script.name
        assert set(named.findall(code)) <= {'"$user"', "rsched-venv"}, script.name


def _entrypoint_head(tmp_path: Path, home: Path, image_home: Path,
                     account: str = "alice") -> subprocess.CompletedProcess:
    """The engine entrypoint up to the ownership repair, in an image built for `account` with the home
    `image_home`."""
    text = (DEPLOY / "docker-entrypoint.sh").read_text(encoding="utf-8")
    stub = tmp_path / "bin" / "getent"
    stub.parent.mkdir()
    stub.write_text(f"#!/bin/sh\necho '{account}:x:1000:1000::{image_home}:/bin/bash'\n", encoding="utf-8")
    stub.chmod(0o755)
    baked = tmp_path / "rsched-user"
    baked.write_text(f"{account}\n", encoding="utf-8")
    head = text[:text.index("# The jails' uv cache")].replace("/etc/rsched-user", str(baked))
    return subprocess.run(["/bin/sh", "-c", head],
                          env={"PATH": f"{stub.parent}:/usr/bin:/bin", "HOME": str(home)},
                          capture_output=True, text=True, timeout=30, check=False)


def test_the_entrypoint_refuses_an_image_built_for_another_home(tmp_path):
    """The daemon would start empty beside the mounted data, and nothing would say so."""
    mounted = tmp_path / "mounted"
    proc = _entrypoint_head(tmp_path, mounted, tmp_path / "baked")
    assert proc.returncode == 78
    assert "docker compose build" in proc.stderr
    assert not mounted.exists()


def test_the_entrypoint_makes_the_homes_under_the_home_compose_sets(tmp_path):
    home = tmp_path / "mounted"
    proc = _entrypoint_head(tmp_path, home, home)
    assert proc.returncode == 0, proc.stderr
    assert (home / "routines").is_dir() and (home / ".local" / "state").is_dir()


@pytest.mark.parametrize(("line", "starts"), [
    ("RSCHED_CONTAINER_USER=bob", False), ('RSCHED_CONTAINER_USER="bob"  # ours', False),
    ("RSCHED_CONTAINER_USER=alice", True), ("RSCHED_CONTAINER_USER='alice'", True),
    ("# RSCHED_CONTAINER_USER=bob", True), ("RSCHED_CONTAINER_USER=", True)])
def test_the_entrypoint_refuses_an_image_built_for_another_account(tmp_path, line, starts):
    """Compose tells the running container no name, so the mounted checkout's `.env` does."""
    home = tmp_path / "mounted"
    checkout = home / "git-repos" / "routine-scheduler"
    checkout.mkdir(parents=True)
    (checkout / ".env").write_text(f"BROWSER_CDP_TOKEN=s3cret\n{line}\n", encoding="utf-8")
    proc = _entrypoint_head(tmp_path, home, home)
    assert proc.returncode == (0 if starts else 78), proc.stderr
    assert (home / "routines").exists() is starts
    assert "s3cret" not in proc.stderr
    if not starts:
        assert "alice" in proc.stderr and "bob" in proc.stderr and "docker compose build" in proc.stderr


# ---- the state inventory ---------------------------------------------------------------------


def _listed(script: Path, **env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, check=False,
                          timeout=30, env={"PATH": "/usr/bin:/bin", **env})


@pytest.fixture
def script(tmp_path) -> Path:
    """The inventory in a checkout of its own, with no instance file."""
    copy = tmp_path / "deploy" / "state-paths.sh"
    copy.parent.mkdir()
    shutil.copy2(DEPLOY / "state-paths.sh", copy)
    return copy


def test_the_instance_file_adds_its_entries_and_changes_no_other(script):
    product = _listed(script)
    assert product.returncode == 0, product.stderr
    assert "required\troutines\n" in product.stdout
    (script.parent / "state-paths.instance").write_text(INSTANCE_PATHS, encoding="utf-8")
    instance = _listed(script)
    assert instance.returncode == 0, instance.stderr
    before, after = product.stdout.splitlines(), instance.stdout.splitlines()
    assert set(after) - set(before) == {"optional\tgit-repos/project-a",
                                        "exclude\tgit-repos/project-a/apps",
                                        "exclude\tgit-repos/project-a/venv"}
    assert set(before) < set(after)


def test_the_environment_names_another_instance_file(script, tmp_path):
    (script.parent / "state-paths.instance").write_text("carry beside\n", encoding="utf-8")
    named = tmp_path / "named"
    named.write_text("carry a folder/with spaces", encoding="utf-8")     # and no last newline
    out = _listed(script, RSCHED_STATE_PATHS_FILE=str(named)).stdout
    assert "optional\ta folder/with spaces\n" in out
    assert "beside" not in out


@pytest.mark.parametrize("line", ["carry", "carry /srv/x", "carry ../x", "carry a/../../x",
                                  "carry # a comment", "carry .", "carry a/./b",
                                  "exclude a/venv/", "exclude ./venv", "exclude venv", "keep x", "git-repos/project-a"])
def test_a_line_it_cannot_read_stops_the_inventory(script, line):
    """Skipped instead, a home would go missing from every backup; a bare exclude would match in
    every home."""
    (script.parent / "state-paths.instance").write_text(line + "\n", encoding="utf-8")
    proc = _listed(script)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "state-paths.instance" in proc.stderr


def test_a_consumer_stops_when_the_named_instance_file_is_missing(tmp_path):
    home, out = instance_home(tmp_path), tmp_path / "bundle.tgz"
    (tmp_path / "state-paths.instance").unlink()
    proc = subprocess.run(["bash", str(DEPLOY / "bundle.sh"), str(out)], capture_output=True,
                          text=True, timeout=60, check=False,
                          env={**script_env(home), "RSCHED_STATE_PATHS_FILE": str(tmp_path / "gone")})
    assert proc.returncode != 0
    assert "cannot read" in proc.stderr
    assert not out.exists()


def test_a_bundle_carries_the_workspace_the_instance_file_names(tmp_path):
    home, out = instance_home(tmp_path), tmp_path / "bundle.tgz"
    assert run_bundle(home, out).returncode == 0
    assert "git-repos/project-a/secrets/token" in archive_files(out)
    (tmp_path / "state-paths.instance").unlink()
    assert run_bundle(home, out).returncode == 0
    assert not [name for name in archive_files(out) if name.startswith("git-repos/project-a")]


# ---- the config digest -----------------------------------------------------------------------


def _digest(config: dict | str, *args: str) -> subprocess.CompletedProcess:
    text = config if isinstance(config, str) else json.dumps(config)
    return subprocess.run([sys.executable, str(DEPLOY / "config-digest.py"), *args], input=text,
                          capture_output=True, text=True, timeout=30, check=False)


def test_a_bind_moved_to_the_override_leaves_the_digest_as_it_was():
    line = "      - ${RSCHED_HOME:-${HOME}}/background:${RSCHED_CONTAINER_HOME:-/home/operator}/background\n"
    text = COMPOSE.read_text(encoding="utf-8")
    assert text.count(line) == 2
    override = f"services:\n  rsched:\n    volumes:\n{line}  desktop:\n    volumes:\n{line}"
    whole, split = resolved(INSTANCE_ENV), resolved(INSTANCE_ENV, override, text=text.replace(line, ""))
    assert whole != split                       # the order differs, and nothing else
    assert _digest(whole).stdout == _digest(split).stdout


def test_the_digest_names_the_part_that_changed_and_shows_no_value():
    old, new = resolved(INSTANCE_ENV), resolved({**INSTANCE_ENV, "BROWSER_CDP_TOKEN": "0ther"})
    before, after = _digest(old), _digest(new)
    changed = set(after.stdout.splitlines()) - set(before.stdout.splitlines())
    assert {line.split()[1] for line in changed} == {"services.chrome", "total"}
    assert "0ther" not in after.stdout + after.stderr


@pytest.mark.parametrize("argument", ["CONTAINER_HOME", "CONTAINER_USER"])
def test_a_build_argument_is_a_part_of_its_own_and_can_be_left_out(argument):
    old, new = resolved(INSTANCE_ENV), resolved(INSTANCE_ENV)
    del old["services"]["rsched"]["build"]["args"][argument]
    changed = (set(_digest(new).stdout.splitlines()) - set(_digest(old).stdout.splitlines()))
    assert {line.split()[1] for line in changed} == {"services.rsched.build", "total"}
    left_out = ("--without-build-arg", argument)
    assert _digest(new, *left_out).stdout == _digest(old, *left_out).stdout


def test_a_commands_words_keep_their_order():
    config = {"services": {"a": {"command": ["x", "y"]}}}
    assert _digest(config).stdout != _digest({"services": {"a": {"command": ["y", "x"]}}}).stdout


@pytest.mark.parametrize("text", ["", "TOKEN=s3cret not json", "{}", "[]"])
def test_input_that_is_no_resolved_config_is_refused_without_being_shown(text):
    proc = _digest(text)
    assert proc.returncode == 2
    assert proc.stdout == "" and "s3cret" not in proc.stderr
