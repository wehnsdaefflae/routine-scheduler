"""The compose file as Compose resolves it, for tests that run without Docker: its variables
interpolated from an environment, and an override file merged over it. Only the forms the tracked
files and the guide use; any other form raises.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
#: An instance's settings, as its `.env` holds them, in invented names.
INSTANCE_ENV = {"HOME": "/home/alice", "RSCHED_HOME": "/srv/data",
                "RSCHED_CONTAINER_HOME": "/home/alice",
                "RSCHED_CONTAINER_USER": "alice", "BROWSER_CDP_TOKEN": "t0k3n"}
#: The least a host has: the shell's own HOME and the one setting the file insists on.
DEFAULT_ENV = {"HOME": "/home/alice", "BROWSER_CDP_TOKEN": "t0k3n"}

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def interpolate(text: str, env: Mapping[str, str]) -> str:
    """`${NAME}`, `${NAME:-default}`, `${NAME:+other}` and `${NAME:?message}`, nested ones too."""
    out, at = [], 0
    while (start := text.find("${", at)) >= 0:
        depth, end = 1, start + 2
        while depth:
            if text.startswith("${", end):
                depth, end = depth + 1, end + 2
                continue
            depth -= text[end] == "}"
            end += 1
        out += [text[at:start], _value(text[start + 2:end - 1], env)]
        at = end
    return "".join([*out, text[at:]])


def _value(expression: str, env: Mapping[str, str]) -> str:
    match = _NAME.match(expression)
    assert match, expression
    value, form, word = env.get(match[0], ""), expression[match.end():][:2], expression[match.end() + 2:]
    if form == ":-":
        return value or interpolate(word, env)
    if form == ":+":
        return interpolate(word, env) if value else ""
    assert form in ("", ":?"), f"a form this reader does not know: {expression}"
    assert value or form == "", f"{match[0]}: {word}"
    return value


def _interpolated(node: object, env: Mapping[str, str]) -> object:
    if isinstance(node, str):
        return interpolate(node, env)
    if isinstance(node, dict):
        return {k: _interpolated(v, env) for k, v in node.items()}
    return [_interpolated(v, env) for v in node] if isinstance(node, list) else node


def _bind(volume: str | dict) -> dict:
    """One volume in Compose's long form."""
    if isinstance(volume, dict):
        return volume
    source, target, *mode = volume.split(":")
    if not source.startswith("/"):
        return {"type": "volume", "source": source, "target": target}
    return {"type": "bind", "source": source, "target": target, "bind": {"create_host_path": True},
            **({"read_only": True} if mode == ["ro"] else {})}


def _merged(base: dict, over: dict) -> dict:
    """Mappings merge key by key and lists append, as Compose merges an override's service."""
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict):
            out[key] = _merged(out.get(key) or {}, value)
        elif isinstance(value, list):
            out[key] = [*(out.get(key) or []), *value]
        else:
            out[key] = value
    return out


def resolved(env: Mapping[str, str], override: str = "", *, text: str | None = None) -> dict:
    """The project `env` and the override file's text resolve to; `text` stands in for the tracked
    compose file."""
    config: dict = {}
    for part in (COMPOSE.read_text(encoding="utf-8") if text is None else text, override):
        config = _merged(config, _interpolated(yaml.safe_load(part) or {}, env))    # type: ignore[arg-type]
    for spec in config["services"].values():
        if "volumes" in spec:
            spec["volumes"] = [_bind(v) for v in spec["volumes"]]
    return config


def guides_override() -> str:
    """The workspace example of the deployment guide: what a person copies into their override."""
    guide = (REPO / "deploy" / "DOCKER.md").read_text(encoding="utf-8")
    section = guide[guide.index("\n### Project workspaces\n"):]
    return section[section.index("```yaml\n") + 8:section.index("\n```\n", section.index("```yaml"))]


def binds(spec: dict) -> list[dict]:
    """A resolved service's bind mounts."""
    return [v for v in spec.get("volumes", []) if v["type"] == "bind"]
