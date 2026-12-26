"""A run context whose util outputs land in a real run dir, for the tests that read what a
util's captured output became."""

from __future__ import annotations

from helpers import run_context
from rsched.engine.loop.run_context import RunContext


def output_ctx(make_routine, slug="spiller", turn=7, run_ts="20260726-120000") -> RunContext:
    return run_context(make_routine(slug=slug), run_ts, turn=turn)


# The names these builders had; an importer still using one moves to the name on the right.
_ctx = output_ctx
