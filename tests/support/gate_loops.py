"""A loop wired for the stage-boundary gate: its usage, phase and stage marks under the test's
control."""

from __future__ import annotations


def _gate_loop(monkeypatch, *, usage, phase="", stages=(), entered=(), stage_mark=None,
               turn=40, turns_left=None, body=6070, remaining=None, real_compact=False):
    """A minimal loop stub for compact_if_needed: 40 messages estimated at 70k tokens
    against a 100k window - between the 0.6 (60k) and 0.8 (80k) thresholds.
    """
    from types import SimpleNamespace

    from rsched.engine.prompt import window

    calls = []
    # The gate now takes the INSTANT digest and starts the archival off the hot path, so a
    # pass shows up as both: "digest" is what the prompt got, "llm" is what was queued.
    monkeypatch.setattr(window.archival, "start",
                        lambda *_a, **_k: calls.append("llm"))
    if not real_compact:
        monkeypatch.setattr(window, "maybe_compact",
                            lambda msgs, *_a, **_k: (calls.append("digest")
                                                     or (msgs, {"elided": 1})))

    class _Reg:
        def for_model(self, kind, models, efforts):
            raise RuntimeError("no tool_call model in this stub")

    coverage = {"declared": list(stages), "entered": list(entered),
                "skipped": [s for s in stages if s not in entered]}
    ctx = SimpleNamespace(server=SimpleNamespace(compaction_model=""),
                          usage=usage, tokens_remaining=lambda: remaining, registry=_Reg(),
                          routine=SimpleNamespace(models={}, efforts={}), run_dir=None, phase=phase,
                          turn=turn, turns_remaining=lambda: turns_left,
                          stage_coverage=lambda: coverage,
                          transcript=SimpleNamespace(event=lambda *a, **k: None),
                          add_usage=lambda u: None)
    loop = SimpleNamespace(ctx=ctx, turn_records=[], _hist_rel="history",
                           _last_compact_after=0, _history_active=False,
                           _hist_note_countdown=0, _stage_mark=stage_mark,
                           _evict_warned=True,   # the pre-eviction warning is its own test
                           messages=[{"role": "user", "content": "x" * body}
                                     for _ in range(40)])
    return loop, calls
