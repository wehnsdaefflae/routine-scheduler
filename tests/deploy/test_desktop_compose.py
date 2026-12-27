"""The agent-desktop sidecar as compose declares it, read as files (no Docker here)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from compose_files import DEFAULT_ENV, INSTANCE_ENV, binds, resolved

REPO = Path(__file__).resolve().parents[2]
UTIL = REPO / "util-seed" / "utils" / "desktop" / "main.py"


def _services() -> dict:
    return yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]


def _binds(spec: dict) -> list[tuple[str, str, bool]]:
    return [(b["source"], b["target"], bool(b.get("read_only"))) for b in binds(spec)]


def _guides_override() -> str:
    """The workspace example of the deployment guide: what a person copies into their override."""
    guide = (REPO / "deploy" / "DOCKER.md").read_text(encoding="utf-8")
    section = guide[guide.index("\n### Project workspaces\n"):]
    return section[section.index("```yaml\n") + 8:section.index("\n```\n", section.index("```yaml"))]


ROOTS = ":".join(f"{INSTANCE_ENV['RSCHED_CONTAINER_HOME']}/git-repos/{name}"
                 for name in ("project-a", "project-b"))
#: The tracked file alone, and with the workspaces the guide's example adds to it.
SHAPES = {"tracked": (DEFAULT_ENV, ""),
          "workspaces": ({**INSTANCE_ENV, "RSCHED_WORKSPACE_ROOTS": ROOTS}, _guides_override())}


@pytest.fixture(params=SHAPES)
def services(request) -> dict:
    env, override = SHAPES[request.param]
    return resolved(env, override)["services"]


def _shared(services: dict) -> list[tuple[str, str, bool]]:
    """The sidecar's binds without its own: its disks, and the host's zone."""
    return [b for b in _binds(services["desktop"])
            if not b[1].endswith("/desktop-vm") and not b[1].startswith("/etc/")]


def test_every_shareable_bind_is_an_engine_bind_with_the_same_mode(services):
    engine, shared = set(_binds(services["rsched"])), _shared(services)
    assert shared, "the desktop mirrors no engine bind at all"
    wider = [b for b in shared if b not in engine]
    assert not wider, f"desktop binds the engine does not have (or with another mode): {wider}"


def test_a_read_only_engine_bind_beneath_a_shared_one_is_mirrored_too(services):
    shared = _shared(services)
    targets = [t for _, t, _ in shared]
    for bind in _binds(services["rsched"]):
        _, target, read_only = bind
        beneath = any(target != t and target.startswith(t.rstrip("/") + "/") for t in targets)
        if read_only and beneath:
            assert bind in shared, f"{target} is read-only for the engine but writable here"


def test_the_share_roots_the_broker_checks_are_the_mirrored_targets(services):
    roots = services["desktop"]["environment"]["DESKTOP_SHARE_ROOTS"].split(":")
    top = {t for _, t, _ in _shared(services)}
    # a read-only folder beneath /srv is a deeper mode, not another root
    top = {t for t in top if not any(t != o and t.startswith(o + "/") for o in top)}
    assert set(roots) == top


def test_the_sidecar_is_opt_in_and_its_doors_are_guarded():
    spec = _services()["desktop"]
    assert spec["profiles"] == ["desktop"]
    env = spec["environment"]
    for token in ("DESKTOP_VM_TOKEN", "DESKTOP_OPERATOR_TOKEN"):
        assert env[token] == "${" + token + ":-}", f"{token} must not be `:?` (see docstring)"
    assert all(p.startswith("127.0.0.1:") for p in spec["ports"]), spec["ports"]
    assert set(spec["cap_add"]) == {"NET_ADMIN"}
    assert set(spec["devices"]) == {"/dev/kvm", "/dev/net/tun"}


def test_the_util_dials_the_address_compose_pins():
    spec = _services()["desktop"]
    address = spec["networks"]["browser"]["ipv4_address"]
    default = re.search(r'^DEFAULT_URL = "([^"]+)"', UTIL.read_text(encoding="utf-8"), re.MULTILINE)
    assert default and default.group(1) == f"http://{address}:8790"


def test_the_entrypoint_keeps_the_two_tokens_apart():
    script = (REPO / "deploy" / "desktop-entrypoint.sh").read_text(encoding="utf-8")
    assert '"$DESKTOP_OPERATOR_TOKEN" = "$DESKTOP_VM_TOKEN"' in script
    assert re.search(r"--token-env DESKTOP_VM_TOKEN \\\n\s+--map \"0\.0\.0\.0:\$\{AGENT_PORT\}",
                     script)
    assert re.search(r"--token-env DESKTOP_OPERATOR_TOKEN \\\n\s+--map \"0\.0\.0\.0:\$\{VNC_PORT",
                     script)


def _dockerignore_admits(path: str) -> bool:
    admitted = False
    for line in (REPO / ".dockerignore").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        negate, pattern = line.startswith("!"), line.lstrip("!").rstrip("/")
        if pattern in ("*", path) or path.startswith(pattern + "/"):
            admitted = negate
    return admitted


def test_every_file_the_dockerfiles_copy_is_admitted_to_the_build_context():
    missing = []
    for dockerfile in [REPO / "Dockerfile", *sorted((REPO / "deploy").glob("Dockerfile*"))]:
        for line in dockerfile.read_text(encoding="utf-8").splitlines():
            if not line.startswith("COPY ") or "--from" in line:
                continue
            words = [w for w in line.split()[1:] if not w.startswith("--")]
            missing += [f"{dockerfile.name}: {source}" for source in words[:-1]
                        if not _dockerignore_admits(source.rstrip("/"))]
    assert not missing, f".dockerignore keeps these COPY sources out: {missing}"


def test_every_size_the_env_file_sets_reaches_the_broker_with_its_own_default():
    """The `.env` table in the guide is a promise: a variable compose does not pass is ignored
    in silence, and a default that differs from the broker's changes a desktop on its own."""
    env = _services()["desktop"]["environment"]
    broker = (REPO / "deploy" / "desktop-broker" / "vms.py").read_text(encoding="utf-8")
    defaults = dict(re.findall(r'num\("(DESKTOP_\w+)", (\d+)\)', broker))
    for name in ("MAX_VMS", "CPUS", "MEM_MB", "IDLE_MIN", "HOME_GB", "ROOT_GB"):
        key = f"DESKTOP_{name}"
        assert env.get(key) == f"${{RSCHED_{key}:-{defaults[key]}}}"
