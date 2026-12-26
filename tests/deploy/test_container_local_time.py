"""The host's local time reaches a container without touching its zone database. Compose mounts the
host's `/etc/localtime` and Docker mounts through a symlink, so the mount and the image that
receives it are held together here, read as files.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

from dockerfiles import stages_of

REPO = Path(__file__).resolve().parents[2]
COMPOSE_FILES = ("docker-compose.yml", "compose.nat64.yml")
LOCALTIME = "/etc/localtime"
ZONES = "/usr/share/zoneinfo"
#: What the base images hold: the link and the entry it leads to.
UTC_ENTRY = f"{ZONES}/Etc/UTC"
#: The compose defaults (`${VAR:-value}`) carry a colon of their own.
VARIABLE = re.compile(r"\$\{[^}]*\}")


def _targets(spec: dict) -> list[str]:
    """Where inside the container each of a service's mounts lands."""
    return [VARIABLE.sub("", vol).split(":")[1] if isinstance(vol, str) and ":" in vol
            else vol["target"] if isinstance(vol, dict) else vol
            for vol in spec.get("volumes", [])]


def _services() -> dict[str, dict]:
    return yaml.safe_load((REPO / COMPOSE_FILES[0]).read_text(encoding="utf-8"))["services"]


def _dockerfiles_receiving_local_time() -> dict[str, Path]:
    """Service → the Dockerfile its image is built from, for each one mounting /etc/localtime. A
    service without a build of its own runs an image a sibling builds."""
    services = _services()
    built = {spec["image"]: REPO / spec["build"].get("dockerfile", "Dockerfile")
             for spec in services.values() if "build" in spec}
    return {name: built[spec["image"]] for name, spec in services.items()
            if LOCALTIME in _targets(spec)}


def _mount_over_local_time(body: list[tuple[str, str]], root: Path) -> tuple[bytes, bytes]:
    """What local time and the zone database's UTC entry hold once the host's zone is mounted on a
    stage's /etc/localtime: the stage's own steps on that path, run under `root` from the base
    image's symlink, then a write through whatever they left — which is what the mount does. A
    package install puts the symlink back, as tzdata's does."""
    link, entry = root / LOCALTIME[1:], root / UTC_ENTRY[1:]
    link.parent.mkdir(parents=True)
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b"utc")
    link.symlink_to(entry)
    for keyword, args in body:
        if keyword == "RUN" and "apt-get install" in args:
            link.unlink()
            link.symlink_to(entry)
        elif keyword == "RUN" and LOCALTIME in args:
            step = args.replace(LOCALTIME, str(link)).replace(ZONES, str(root / ZONES[1:]))
            subprocess.run(["/bin/bash", "-euo", "pipefail", "-c", step], check=True)
    link.write_bytes(b"host")
    return link.read_bytes(), entry.read_bytes()


@pytest.mark.parametrize("service", ["rsched", "uitest", "chrome", "desktop"])
def test_mounting_the_hosts_local_time_leaves_the_zone_databases_utc_alone(service, tmp_path):
    dockerfile = _dockerfiles_receiving_local_time()[service]
    held = _mount_over_local_time(stages_of(dockerfile)[-1]["body"], tmp_path)
    assert held == (b"host", b"utc"), (
        f"{dockerfile.name} leaves {LOCALTIME} a symlink into the zone database, so the mount of "
        f"`{service}` makes the zone named UTC the host's: replace it with a file after the last "
        "apt-get")


def test_every_service_that_mounts_local_time_is_checked_above():
    assert set(_dockerfiles_receiving_local_time()) == {"rsched", "uitest", "chrome", "desktop"}


@pytest.mark.parametrize("after", [
    [],
    [("RUN", f"rm {LOCALTIME} && cp {UTC_ENTRY} {LOCALTIME}"), ("RUN", "apt-get install -y tzdata")],
    [("RUN", f"ln -sf {ZONES}/Etc/UTC {LOCALTIME}")],
])
def test_a_link_left_or_made_again_is_the_defect(after, tmp_path):
    """The base image as it comes, a later package install, and a link by hand."""
    assert _mount_over_local_time(after, tmp_path) == (b"host", b"host")


@pytest.mark.parametrize("compose", COMPOSE_FILES)
def test_nothing_is_mounted_into_the_zone_database(compose):
    services = yaml.safe_load((REPO / compose).read_text(encoding="utf-8"))["services"]
    into = {name: target for name, spec in services.items() for target in _targets(spec)
            if (target + "/").startswith(ZONES + "/") or (ZONES + "/").startswith(target + "/")}
    assert into == {}
