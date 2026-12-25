"""The ENGINE'S always-on prompt, held to a shrink-only budget — the same ratchet the file-size
bar is (test_file_size.py), over the one body every turn of every run re-sends.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BUDGET = Path(__file__).with_name("prompt_budget.json")
CONTRACT = ("harness", "schema", "example")


def _measure(tmp_path: Path, *, conversation: bool) -> dict[str, int]:
    """The composed contract's section sizes, for a scheduled ROUTINE or a root CONVERSATION.

    A conversation is a routine-shaped dir directly under the server's `conversations_home`
    (engine/runkind.is_conversation), and that is the whole difference: it is offered the kinds
    a conversation gets — `detach` above all — so its contract is a DIFFERENT body of text,
    re-sent on every turn of every reply just as the routine's is.
    """
    import yaml

    from helpers import run_context, server_config
    from rsched.core.actionkinds import KINDS
    from rsched.engine.prompt.composer import system_sections
    from rsched.engine.prompt.digest import state_digest
    from rsched.permissions.grantpolicy import GrantPolicy

    parent = "conversations" if conversation else "routines"
    d = tmp_path / parent / "budget"
    (d / "state").mkdir(parents=True)
    (d / "routine.yaml").write_text(yaml.safe_dump(
        {"name": "Budget", "slug": "budget", "enabled": True, "description": "fixed",
         "schedule": {"cron": "0 7 * * 1", "tz": "Europe/Berlin"}}),
        encoding="utf-8")
    (d / "main.md").write_text("## Run flow\n", encoding="utf-8")
    ctx = run_context(d, "20261025-070000",
                      server=server_config(libraries_home=tmp_path / "libraries",
                                           conversations_home=tmp_path / "conversations"))
    ctx.grants = GrantPolicy(actions=frozenset(KINDS), reminders="local")
    sections = dict(system_sections(ctx, "## Run flow", "task", state_digest(d, [], []), []))
    # the routine's own path is the one run-specific string the contract quotes: measured
    # without it, the count is the same wherever the measuring directory happens to be
    return {name: len(sections[name].replace(str(tmp_path), "")) for name in CONTRACT}


def contract_chars(tmp_path: Path) -> dict[str, int]:
    """The ROUTINE contract's sections, plus `conversation` — the whole conversation-side body.

    D308: the conversation's own copy was not metered at all, so the `detach` bullet and every
    other conversation-only kind could grow without limit while this ratchet reported a steady
    contract. It is one number rather than a second section breakdown: what matters is that it
    cannot grow, and the sections it is made of are the same three.
    """
    now = _measure(tmp_path, conversation=False)
    talk = _measure(tmp_path / "talk", conversation=True)
    return {**now, "conversation": sum(talk.values())}


def test_the_engine_contract_never_grows(tmp_path):
    ceiling = json.loads(BUDGET.read_text(encoding="utf-8"))
    now = contract_chars(tmp_path)
    # `total` stays the ROUTINE contract, so the ceiling and every reason recorded for a past
    # raise keep meaning exactly what they meant; the conversation is its own figure below.
    total = sum(now[name] for name in CONTRACT)
    assert total <= ceiling["total"], (
        f"the engine's always-on contract grew to {total} chars (ceiling {ceiling['total']}, "
        f"{now}): every turn of every run re-sends it. Cut something else to pay for it, or "
        "raise the ceiling in tests/engine/prompt/prompt_budget.json with the reason in the commit.")
    assert total >= ceiling["total"], (
        f"the contract shrank to {total} chars (ceiling {ceiling['total']}): lock the cut in "
        "with `python tests/engine/prompt/test_prompt_budget.py --update`, or it is room to re-grow.")


def test_the_conversation_contract_never_grows_either(tmp_path):
    """D308: a CONVERSATION's contract is a different body of text — it is offered `detach`,
    `create_routine` and `manage_lane`, which no scheduled routine sees — and until this it was
    metered nowhere, so those bullets could grow while the routine ceiling read steady.
    """
    ceiling = json.loads(BUDGET.read_text(encoding="utf-8"))
    if "conversation" not in ceiling:
        raise AssertionError("tests/engine/prompt/prompt_budget.json carries no `conversation` ceiling — "
                             "lock it with `python tests/engine/prompt/test_prompt_budget.py --update`")
    now = contract_chars(tmp_path)["conversation"]
    assert now <= ceiling["conversation"], (
        f"the CONVERSATION's always-on contract grew to {now} chars (ceiling "
        f"{ceiling['conversation']}): every turn of every reply re-sends it. Pay for an "
        "addition by cutting the same number elsewhere in it, or raise the ceiling in "
        "tests/engine/prompt/prompt_budget.json with the reason in the commit.")
    assert now >= ceiling["conversation"], (
        f"the conversation contract shrank to {now} chars (ceiling "
        f"{ceiling['conversation']}): lock the cut in with "
        "`python tests/engine/prompt/test_prompt_budget.py --update`, or it is room to re-grow.")


if __name__ == "__main__" and "--update" in sys.argv:
    import tempfile

    sys.path[:0] = [str(Path(__file__).parents[2] / "support"), str(Path(__file__).parents[3] / "src")]
    with tempfile.TemporaryDirectory() as tmp:
        now = contract_chars(Path(tmp))
    # `total` is the ROUTINE contract alone — `conversation` rides `now` as its own ceiling,
    # and summing it in would silently redefine every figure this file records.
    total = sum(now[name] for name in CONTRACT)
    prior = json.loads(BUDGET.read_text(encoding="utf-8")) if BUDGET.exists() else {}
    old = prior.get("total")
    if old is not None and total > old:
        sys.exit(f"refusing to raise the ceiling {old} → {total}: edit prompt_budget.json by hand")
    # Carry every key this does NOT compute — `note` holds the reason each past raise was
    # allowed, which is the only record of what the contract was permitted to grow for. The
    # first version wrote `{"total": total, **now}` and silently dropped it: one `--update`
    # erased D212's +1382 and D118's +524 justifications while reporting success.
    carried = {k: v for k, v in prior.items() if k not in {"total", *now}}
    BUDGET.write_text(json.dumps({"total": total, **now, **carried}, indent=1) + "\n",
                      encoding="utf-8")
    sys.stdout.write(f"engine contract ceiling: {total} chars {now}\n")
