"""The images this deployment builds and pulls, and the rsched service's health probe — read as
files, because there is no CI and the images are built on the host, so whatever can be held
without a Docker daemon is held here.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import make_test_server
from rsched.web.app import create_app

REPO = Path(__file__).resolve().parents[1]
COMPOSE = REPO / "docker-compose.yml"
ENGINE = REPO / "Dockerfile"
DOCKERFILES = sorted({ENGINE, *(REPO / "deploy").glob("Dockerfile*")})
#: `name:tag@sha256:<64 hex>` — the tag for the reader, the digest for Docker.
PINNED = re.compile(r"^(?P<name>[a-z0-9][a-z0-9._/-]*):(?P<tag>\w[\w.-]{0,127})"
                    r"@sha256:[0-9a-f]{64}$")
PIPEFAIL_SHELL = ["/bin/bash", "-o", "pipefail", "-c"]
#: The decision of 2026-10 (Node 24 LTS); the next LTS is a decision too, made here and in the
#: Dockerfile together.
NODE_MAJOR = "24"


def _instructions(path: Path) -> list[tuple[str, str]]:
    """(KEYWORD, arguments) per instruction, the way Docker's parser reads them: comment lines are
    dropped — even inside a continued RUN, which these files use — and `\\` continuations joined."""
    found: list[tuple[str, str]] = []
    pending = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        keyword, _, args = (pending + line).partition(" ")
        found.append((keyword.upper(), args.strip()))
        pending = ""
    return found


def _stages(path: Path) -> list[dict]:
    """Each build stage: what its FROM names, the stage's own name, and its instructions."""
    stages: list[dict] = []
    for keyword, args in _instructions(path):
        if keyword == "FROM":
            words = [w for w in args.split() if not w.startswith("--")]   # --platform=…
            named = len(words) == 3 and words[1].upper() == "AS"
            stages.append({"ref": words[0], "name": words[2].lower() if named else None,
                           "body": []})
        elif stages:        # an ARG before the first FROM belongs to no stage
            stages[-1]["body"].append((keyword, args))
    return stages


def _compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


def _seconds(duration: str) -> float:
    """A compose duration ("30s", "5m", "1m30s") in seconds."""
    units = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}
    parts = re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", duration)
    assert parts and "".join(n + u for n, u in parts) == duration, f"not a duration: {duration}"
    return sum(float(n) * units[u] for n, u in parts)


def test_this_file_checks_every_dockerfile_compose_builds():
    """A new service built from a Dockerfile elsewhere would otherwise escape every check below."""
    built = set()
    for spec in _compose()["services"].values():
        build = spec.get("build")
        if build is not None:
            context, dockerfile = ((build, "Dockerfile") if isinstance(build, str) else
                                   (build.get("context", "."), build.get("dockerfile", "Dockerfile")))
            built.add((REPO / context / dockerfile).resolve())
    assert built == set(DOCKERFILES), f"compose builds {sorted(built)}, this file checks {DOCKERFILES}"


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.name)
def test_every_base_image_is_pinned_by_digest_and_keeps_its_tag(dockerfile):
    names: set[str] = set()
    for stage in _stages(dockerfile):
        ref = stage["ref"]
        assert ref.lower() in names or PINNED.match(ref), (
            f"{dockerfile.name}: FROM {ref} — pin it as <name>:<tag>@sha256:<index digest>, the "
            "tag kept for the reader (deploy/DOCKER.md, 'The image', says how to resolve one)")
        if stage["name"]:
            names.add(stage["name"])


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.name)
def test_copy_from_names_a_stage_never_an_image(dockerfile):
    """`COPY --from=<image>` pulls that image with no FROM line to pin it — and when a stage is
    deleted, a COPY naming it by an image's name silently pulls that image's `latest`."""
    names: set[str] = set()
    for stage in _stages(dockerfile):
        for keyword, args in stage["body"]:
            sources = re.findall(r"--from=(\S+)", args) if keyword in ("COPY", "ADD") else []
            unnamed = [s for s in sources if s.lower() not in names and not s.isdigit()]
            assert not unnamed, f"{dockerfile.name}: {keyword} --from={unnamed} names no stage"
        if stage["name"]:
            names.add(stage["name"])


def test_every_image_compose_pulls_is_pinned():
    """No service pulls an image today — the last one, the subscription proxy, left with 0.483.0
    for its own gateway repo — so this holds the NEXT one to the pin. What keeps it from passing
    vacuously is the split it depends on: every service is either built here or reuses an image
    a sibling builds, and a pulled one is whatever is left."""
    services = _compose()["services"]
    # An image ANOTHER service builds here is not pulled: `uitest` runs the engine's own
    # `rsched:latest` on purpose (the suite must test production's interpreter and packages).
    built = {spec["image"] for spec in services.values() if "build" in spec and "image" in spec}
    assert "rsched:latest" in built, "the check no longer sees the images built here"
    reused = {name for name, spec in services.items()
              if "build" not in spec and spec.get("image") in built}
    assert "uitest" in reused, "the check no longer tells a reused image from a pulled one"
    pulled = {name: spec["image"] for name, spec in services.items()
              if "image" in spec and "build" not in spec and spec["image"] not in built}
    loose = {name: image for name, image in pulled.items() if not PINNED.match(image)}
    assert not loose, f"pulled by a tag that moves: {loose}"


@pytest.mark.parametrize("dockerfile", DOCKERFILES, ids=lambda p: p.name)
def test_every_shell_form_run_is_bash_with_pipefail(dockerfile):
    """SHELL is per STAGE: a new FROM starts again from /bin/sh, so each stage that runs anything
    sets it before its first RUN. An exec-form RUN (a JSON array) runs no shell at all."""
    runs = 0
    for stage in _stages(dockerfile):
        shell = None
        for keyword, args in stage["body"]:
            if keyword == "SHELL":
                shell = json.loads(args)
            elif keyword == "RUN" and not args.startswith("["):
                runs += 1
                assert shell == PIPEFAIL_SHELL, (
                    f"{dockerfile.name}: RUN {args[:60]}… runs under {shell or '/bin/sh'}; "
                    f"set SHELL {json.dumps(PIPEFAIL_SHELL)} before it")
    assert runs, f"{dockerfile.name} runs nothing — the check above checked nothing"


def test_node_is_24_lts_copied_from_the_official_image_and_nowhere_else():
    stages = _stages(ENGINE)
    node = []
    for stage in stages:
        pin = PINNED.match(stage["ref"])
        if pin and pin["name"].removeprefix("docker.io/").removeprefix("library/") == "node":
            node.append((stage["name"], pin["tag"]))
    assert len(node) == 1 and node[0][0], "the engine image takes Node from ONE named stage"
    stage_name, tag = node[0]
    assert re.split(r"[.-]", tag)[0] == NODE_MAJOR, f"node:{tag} is not Node {NODE_MAJOR} LTS"
    final = stages[-1]["body"]
    copied = {args.split()[-1] for keyword, args in final
              if keyword == "COPY" and f"--from={stage_name}" in args}
    assert "/usr/local/bin/node" in copied and "/usr/local/lib/node_modules" in copied, copied
    # a second source would put another Node on PATH: NodeSource's repo, or Debian's own package
    runs = " && ".join(args for keyword, args in final if keyword == "RUN")
    assert "nodesource" not in runs.lower(), "Node comes from the node-dist stage, not NodeSource"
    for step in runs.split("&&"):
        if "apt-get install" in step:
            assert not {"nodejs", "npm"} & set(step.split()), f"apt installs a second Node: {step}"


def _healthcheck() -> dict:
    check = _compose()["services"]["rsched"].get("healthcheck")
    assert check and not check.get("disable"), "the rsched service has no healthcheck"
    return check


def _probe_url() -> str:
    test = _healthcheck()["test"]
    assert test[0] == "CMD", "exec form: the probe runs no shell, so nothing is interpolated"
    urls = [arg for arg in test if arg.startswith("http")]
    assert len(urls) == 1, test
    return urls[0]


def test_the_probed_path_answers_without_a_token(tmp_path):
    """The probe carries no credential, so the path it asks for must be one the app serves to
    anybody — checked through the real auth rules, with auth ON (the 401 says so)."""
    path = urlparse(_probe_url()).path
    with TestClient(create_app(make_test_server(tmp_path), with_scheduler=False)) as client:
        assert client.get("/api/status").status_code == 401
        answer = client.get(path)
    assert answer.status_code == 200, f"{path} answers {answer.status_code} without a token"


def test_the_probe_carries_no_credential_and_uses_a_tool_the_image_installs():
    test = _healthcheck()["test"]
    assert not re.search(r"authorization|bearer|token", " ".join(test), re.IGNORECASE), test
    # without --fail curl exits 0 on a 401 or a 500: a probe that cannot fail
    assert test[1] == "curl" and "--fail" in test, test
    installed = set()
    for keyword, args in _stages(ENGINE)[-1]["body"]:
        if keyword == "RUN":
            for step in args.split("&&"):
                if "apt-get install" in step:
                    installed |= set(step.split())
    assert test[1] in installed, f"the probe runs {test[1]}, which the engine image never installs"


def test_the_probe_reaches_the_port_compose_publishes():
    service = _compose()["services"]["rsched"]
    url = urlparse(_probe_url())
    published = {str(p).rsplit(":", 1)[-1] for p in service["ports"]}
    assert url.hostname == "127.0.0.1" and str(url.port) in published, (url, published)
    # a loopback probe needs a daemon that listens there too
    assert service["environment"]["RSCHED_BIND"] == "0.0.0.0"  # noqa: S104 — the value under test
    # …and must not be handed to an egress proxy the container's environment names: curl then
    # dials the proxy instead, and the service reads unhealthy for as long as the proxy is set
    test = _healthcheck()["test"]
    assert "--noproxy" in test and test[test.index("--noproxy") + 1] == "*", test


def test_the_probe_gives_a_boot_time_to_finish():
    """The port opens only after the boot sequence — `uv run`'s re-sync, the one-shot
    migrations, the seed sync, the library adoption (a clone, on a fresh host). Misses inside
    `start_period` do not count; after it, one slow answer is not a verdict. A field left out
    takes Docker's own default, which is what a deleted line would leave behind."""
    check = _healthcheck()
    interval = _seconds(check.get("interval", "30s"))
    timeout = _seconds(check.get("timeout", "30s"))
    assert _seconds(check.get("start_period", "0s")) >= 120, "a booting daemon would read unhealthy"
    assert timeout < interval, "a probe must end before the next one starts"
    assert check.get("retries", 3) >= 2, "one slow answer would read unhealthy"
    test = check["test"]
    if "--max-time" in test:   # curl gives up first, so the health log says what curl saw
        assert float(test[test.index("--max-time") + 1]) < timeout


def test_the_claude_cli_is_pinned_like_every_other_dependency():
    """`npm install -g <pkg>` with no version takes whatever was published that day, so two
    rebuilds of one commit ship different CLIs with nothing in the repository to say why — the
    one kind of failure that cannot be bisected, which is why every FROM above is pinned by
    digest and uv by version (hadolint DL3016, SD2.6). This one is also a native binary placed by
    a postinstall, i.e. the part most likely to change under us.
    """
    dockerfile = ENGINE.read_text(encoding="utf-8")
    installs = [line for line in dockerfile.splitlines() if "npm install -g" in line]
    assert installs, "the engine image no longer installs anything through npm"
    for line in installs:
        for package in re.findall(r"@[\w-]+/[\w-]+", line):
            if f"--allow-scripts={package}" in line:
                continue           # names the package for npm's allow-list, not an install target
            assert re.search(rf"{re.escape(package)}@(\$\{{\w+\}}|[\d.]+)", line), (
                f"{package} is installed unpinned: {line.strip()}")
    pinned = re.search(r"^ARG CLAUDE_CODE_VERSION=(.+)$", dockerfile, re.MULTILINE)
    assert pinned, "CLAUDE_CODE_VERSION is not declared as an ARG with a default"
    assert re.fullmatch(r"[\d.]+", pinned.group(1).strip()), pinned.group(1)


def _hypervisor_installs() -> dict[Path, str]:
    """Each Dockerfile that downloads cloud-hypervisor, with its text."""
    texts = {path: path.read_text(encoding="utf-8") for path in DOCKERFILES}
    return {path: text for path, text in texts.items()
            if "cloud-hypervisor/releases/download" in text}


def test_one_hypervisor_version_and_checksum_set_across_every_image_that_installs_it():
    """Two images run guests now — the desktop service's VMs and, since D309, the engine image
    where D170 phase 1 is measured — and a measurement made against a different hypervisor build
    from the one production runs answers about the wrong binary. So the version and the checksums
    are one set, bumped in both files together; the alternative is a drift with nothing in the
    repository to say which image got which, the same failure every FROM above is pinned against.
    """
    installs = _hypervisor_installs()
    assert len(installs) >= 2, (
        f"only {sorted(p.name for p in installs)} installs cloud-hypervisor — this check needs "
        "the engine image (D309) and the desktop image to compare")
    versions, checksums = {}, {}
    for path, text in installs.items():
        pinned = re.search(r"^ARG CH_VERSION=(\S+)$", text, re.MULTILINE)
        assert pinned, f"{path.name} downloads cloud-hypervisor without an ARG CH_VERSION pin"
        versions[path.name] = pinned.group(1)
        checksums[path.name] = dict(sorted(
            (name, digest) for digest, name in
            re.findall(r"'([0-9a-f]{64})\s+(/usr/local/bin/\S+)'", text)))
        assert checksums[path.name], f"{path.name} names no sha256 for what it downloads"
    assert len(set(versions.values())) == 1, f"the images disagree on the version: {versions}"
    first = next(iter(checksums.values()))
    assert all(digests == first for digests in checksums.values()), (
        f"same version, different checksums — one of these is wrong: {checksums}")


@pytest.mark.parametrize("dockerfile", sorted(_hypervisor_installs()), ids=lambda p: p.name)
def test_a_downloaded_hypervisor_is_verified_and_then_actually_run(dockerfile):
    """A release asset is fetched over the network, so the build must prove it got the bytes it
    pinned AND that they run: `curl -fsSL` alone leaves a truncated or platform-wrong static
    binary in place, and the failure then surfaces at the first micro-VM call inside a run,
    where nothing can act on it. This is the same reason the claude CLI's install ends in
    `claude --version`.
    """
    text = dockerfile.read_text(encoding="utf-8")
    step = next(args for keyword, args in _instructions(dockerfile)
                if keyword == "RUN" and "cloud-hypervisor/releases/download" in args)
    assert "sha256sum -c" in step, f"{dockerfile.name}: the download is never checksum-verified"
    assert "chmod +x" in step, f"{dockerfile.name}: the downloaded binary is never made executable"
    if dockerfile != ENGINE:
        return    # the desktop image does not run it yet; see the next test for why that is here
    runs_it = "cloud-hypervisor --version" in text or "cloud-hypervisor -V" in text
    assert runs_it, (
        f"{dockerfile.name}: nothing runs cloud-hypervisor during the build, so a stub or a "
        "wrong-platform binary ships as a green image")


def test_the_desktop_image_still_does_not_run_what_it_downloaded():
    """Held as it IS, not as it should be. `deploy/Dockerfile.desktop` verifies the checksum and
    stops there, so a static binary that is intact but unrunnable in that image (a missing
    loader, a wrong platform) ships green and fails at the first desktop VM instead. D309
    authorized the ENGINE image only, so this records the gap where the next reader of these
    pins will see it rather than editing a file nobody decided on — and it reds the moment
    somebody fixes the desktop image, which is the signal to fold the two tests back into one.
    """
    desktop = REPO / "deploy" / "Dockerfile.desktop"
    text = desktop.read_text(encoding="utf-8")
    assert "cloud-hypervisor/releases/download" in text, "the desktop image no longer installs it"
    assert "cloud-hypervisor --version" not in text, (
        "the desktop image now runs the hypervisor it downloads — delete this test and drop the "
        "`if dockerfile != ENGINE` escape from the one above, so both images are held to it")


def test_the_engine_image_builds_virtiofsd_from_a_verified_crate_and_runs_it():
    """D170 shares a run's roots into its micro-VM through virtiofsd, which runs where the
    hypervisor runs — in this image, never on the host. Debian ships it only from trixie on, whose
    binary needs a newer glibc than this base, so it is built from the crates.io release: the
    crate checksum-verified against a pinned sha256, its own lockfile honoured, and the result run
    at build time, so a missing library reds the build rather than the first shared root."""
    stages = _stages(ENGINE)
    build = next(stage for stage in stages if stage["name"] == "virtiofsd-build")
    assert any(re.fullmatch(r"VIRTIOFSD_SHA256=[0-9a-f]{64}", args)
               for keyword, args in build["body"] if keyword == "ARG"), "no pinned checksum"
    step = " ".join(args for keyword, args in build["body"] if keyword == "RUN")
    assert "sha256sum -c" in step, "the crate is never checksum-verified"
    assert "--locked" in step, "the build may resolve dependencies the release did not ship"
    final = stages[-1]["body"]
    assert ("COPY", "--from=virtiofsd-build /virtiofsd /usr/local/bin/virtiofsd") in final
    assert ("RUN", "virtiofsd --version") in final, "nothing runs virtiofsd during the build"
