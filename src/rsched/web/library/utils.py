"""Global utils on the Library tab: read one, save one, delete one.

A util is the one library kind whose save EXECUTES something, so its save is gated by a selftest.
The functions here are called by `documents`, whose `{kind}/{slug}` routes would shadow any
route this module registered.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

from rsched.core.ids import is_slug
from rsched.engine.observations.truncation import truncate
from rsched.execution import utils_stage
from rsched.git import libgit
from rsched.sandbox import sandbox
from rsched.utils import headercheck, library
from rsched.web.routines.lookup import server_of

from .impact import require_digest


def util_detail(request: Request, name: str) -> dict:
    content = library.read_util(server_of(request).libraries_home, name)
    if content is None:
        raise HTTPException(404, f"no util {name!r}")
    return {"name": name, "content": content}


def save_util(request: Request, name: str, content: str, impact_digest: str | None) -> dict:
    """Create or revise a util (committed). The candidate is selftested under a throwaway slug
    and installed only when that passes, so no routine can call a script nothing has tested.
    """
    server = server_of(request)
    if not is_slug(name):   # the library's own backstop would answer a 500
        raise HTTPException(400, f"invalid util name {name!r} — lowercase a-z, 0-9 and -")
    if name.startswith(library.STAGING_PREFIX):
        # such a name is hidden from the catalog and swept as a stale candidate
        raise HTTPException(400, f"{library.STAGING_PREFIX!r} is reserved for utils being "
                                 "selftested before install — pick another name")
    problems = headercheck.header_problems(content)
    if problems:
        raise HTTPException(422, "header problems (not saved): " + "; ".join(problems))
    require_digest(request, "utils", name, content, impact_digest)
    library.ensure_library(server.libraries_home, remote=server.libraries_remote)
    ok, output = utils_stage.write_selftested(
        server.libraries_home, name, content, policy=sandbox.base_policy(server),
        message=f"revise {name} via web", routines_home=server.routines_home)
    if not ok:
        # head AND tail: a traceback's end is what the repair needs
        raise HTTPException(422, "selftest failed (never installed, not committed):\n"
                                 + truncate(output, cap=2000)[0])
    return {"ok": True}


def delete_util(request: Request, name: str) -> dict:
    """Delete a util's whole directory (committed, so git history can restore it). Routines
    discover utils live, so the catalog shrinks at their next run.
    """
    server = server_of(request)
    if not library.exists(server.libraries_home, name):
        raise HTTPException(404, f"no util {name!r}")
    library.remove_util_file(server.libraries_home, name)
    libgit.commit(server.libraries_home, f"delete util {name} via web",
                  routines_home=server.routines_home, paths=[f"utils/{name}"])
    return {"ok": True}
