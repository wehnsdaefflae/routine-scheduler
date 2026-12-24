"""Every judge model in use, and a CANDIDATE named by `RSCHED_JUDGE_MODEL`, agrees with the
person's labels on the live judge eval set (D259 item 2) — real model calls, so gated behind
RSCHED_LIVE_TESTS=1, and skipped while the set holds too few labels to measure anything.
Read-only: the score is not recorded (`rsched judge-evals score` records one)."""

import os

import pytest

from rsched.cli.cli_judgeevals import answers, judge
from rsched.config import load_routine, load_server_config
from rsched.config.base import role_default_model
from rsched.core.paths import config_file
from rsched.measures import judgeevals

pytestmark = pytest.mark.skipif(os.environ.get("RSCHED_LIVE_TESTS") != "1",
                                reason="set RSCHED_LIVE_TESTS=1 for the live judge eval")

#: The operator's REAL config, taken at import, before `_hermetic_home` redirects RSCHED_CONFIG.
REAL_CONFIG = config_file()


def _judge_models(server) -> list[str]:
    """The instance's tool_call default, every routine's own tool_call, and the candidate."""
    names = {role_default_model(server, "tool_call")[0]}
    for d in sorted(server.routines_home.iterdir()):
        if (d / "routine.yaml").is_file():
            cfg, _problems = load_routine(d)
            names.add((cfg.models or {}).get("tool_call", "") if cfg else "")
    names.add(os.environ.get("RSCHED_JUDGE_MODEL", ""))
    return sorted(n for n in names if n)


def test_every_judge_model_passes_the_judge_eval_set():
    server, _ = load_server_config(REAL_CONFIG)
    home = server.routines_home
    labelled = judgeevals.labels(home)
    if sum(r["label"] in ("judge", "run") for r in labelled.values()) < judgeevals.MIN_LABELLED:
        pytest.skip("too few decisive labels in the judge eval set to measure a model")
    cases = judgeevals.read_cases(home)
    failed = {}
    for name in _judge_models(server):
        _name, ask = judge(server, name)
        result = judgeevals.score(answers(cases, labelled, ask), labelled)
        if not result["passed"]:
            failed[name] = result
    assert not failed, f"judge models below the bar: {failed}"
