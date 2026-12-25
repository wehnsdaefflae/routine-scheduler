"""The instance a command acts on: its server config, and where a named routine lives.

Every command loads the config through here, so one patched seam (`load_server_config` in this
module) keeps a test off the production instance. `engine-run` is the exception: it reads only
the config file it was handed.
"""

from __future__ import annotations

import sys
from pathlib import Path

from rsched.config import ServerConfig, load_server_config
from rsched.core.paths import expand
from rsched.runs import registry

#: The log line every command writes. It lives HERE, with the seam each command already
#: imports, so one command's logging format costs no import of another command's module.
#: The level name has to be in it: the daemon finds an engine's warnings in its stderr by it.
LOG_FORMAT = "%(asctime)s %(name)s %(levelname)s %(message)s"


def read_config() -> tuple[ServerConfig, list[str]]:
    """This instance's config and what is wrong with it."""
    return load_server_config()


def load_server(problem_label: str = "") -> ServerConfig:
    """This instance's config, its problems printed under `problem_label` — silently without one.

    Problems go to stderr: stdout carries the command's document, which a pipe must be able to
    parse exactly when the config is broken.
    """
    server, problems = read_config()
    if problem_label:
        for line in problems:
            print(f"{problem_label}: {line}", file=sys.stderr)
    return server


def routine_dir(server: ServerConfig, slug_or_path: str) -> Path:
    """The directory of a routine named by path or by slug; it need not exist."""
    path = expand(slug_or_path)
    if path.is_dir() and (path / "routine.yaml").exists():
        return path
    return server.routines_home / slug_or_path


def run_owner_dir(server: ServerConfig, slug: str) -> Path:
    """The directory of whatever holds `slug`'s runs: a routine, a conversation or a detached
    task. An unknown slug resolves under the routines home, where it has no runs.
    """
    for home in registry.all_homes(server):
        if (home / slug / "routine.yaml").is_file():
            return home / slug
    return server.routines_home / slug
