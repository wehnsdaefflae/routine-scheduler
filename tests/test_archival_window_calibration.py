"""An archival candidate is fit-tested against the window THIS RUN measured, not the catalog's."""

from types import SimpleNamespace

from rsched.config import ModelRef
from rsched.engine.prompt import window

#: A million-token window — the shape the operator's failure actually happened on. The tool-call
#: candidate is the same model, so the ONLY difference between the two refs below is which of
#: them the picker corrects.
BIG = ModelRef(endpoint="ep", model="opus", name="opus",
               context_tokens=1_000_000, max_tokens=8_000)

#: Per message of the middle. 20 of these estimate ~600,000 tokens, which fits 0.7 x 1,000,000
#: (so the catalog window accepts the archival) and does not fit 0.7 x (1,000,000 / 1.6) (so a
#: run that has measured itself light must decline it).
MIDDLE_CHARS = 105_000


def _loop(monkeypatch, ratio: float, selected: list, events: list):
    """A run at the moment its prompt crosses the compaction gate."""
    ctx = SimpleNamespace(
        server=SimpleNamespace(compaction_model=""),
        routine=SimpleNamespace(models={}, efforts={}),
        usage={}, phase="", tokens_remaining=lambda: None,
        stage_coverage=lambda: {"declared": [], "entered": [], "skipped": []},
        registry=SimpleNamespace(for_model=lambda *_a: ("tool-endpoint", BIG)),
        transcript=SimpleNamespace(event=lambda kind, data: events.append(data)))
    messages = ([{"role": "user", "content": "x" * 1_000}] * 6
                + [{"role": "user", "content": "x" * MIDDLE_CHARS}] * 20
                + [{"role": "user", "content": "x" * 1_000}] * 24)
    loop = SimpleNamespace(ctx=ctx, messages=messages, turn_records=[], _last_compact_after=0,
                           _stage_mark=None, _token_ratio=ratio)
    monkeypatch.setattr(window, "_warn_before_eviction", lambda *_a: False)
    monkeypatch.setattr(window, "maybe_compact",
                        lambda msgs, *_a: (msgs[:6] + msgs[-24:], {"mode": "digest"}))
    monkeypatch.setattr(window.archival, "start",
                        lambda *a: selected.append(a[3].context_tokens))
    return loop


def test_an_unmeasured_run_archives_on_the_catalog_window(monkeypatch):
    """The green direction: nothing measured, nothing corrected — the archive is started."""
    selected, events = [], []
    window.compact_if_needed(_loop(monkeypatch, 1.0, selected, events), "main-endpoint", BIG)

    assert selected == [1_000_000]
    assert events[-1]["archival"] == "background"


def test_a_run_measured_light_declines_the_candidate_the_catalog_would_accept(monkeypatch):
    """The defect: the tool-call candidate was taken on its CATALOG window while the run had
    measured its own estimate 1.6x light, and the archival went over the provider's limit.
    Every candidate is now declined in the units the fit test measures in, and the
    deterministic digest stands for those turns."""
    selected, events = [], []
    window.compact_if_needed(_loop(monkeypatch, 1.6, selected, events), "main-endpoint", BIG)

    assert selected == []
    assert "no available model can archive it" in events[-1]["archival_skipped"]
    # and it reports the window it actually judged against, not the catalog's
    assert "1,000,000-token window" not in events[-1]["archival_skipped"]
