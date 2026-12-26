"""The model that archives a run's evicted middle: how the setting is saved, and which model an
archival is given."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from rsched.config import ModelRef, load_server_config
from rsched.engine.prompt import window
from rsched.web.app import create_app
from servers import make_test_server


def _no_stages() -> dict:
    """A single-file recipe: no stage can be reached, so no boundary takes a pass."""
    return {"declared": [], "entered": [], "skipped": []}


def test_compaction_setting_validates_persists_clears_and_guards_deletion(tmp_path):
    server = make_test_server(tmp_path)
    with TestClient(create_app(server, with_scheduler=False)) as c:
        c.headers["Authorization"] = "Bearer test-token"
        assert c.get("/api/settings/endpoints").json()["compaction_model"] is None
        url = "/api/settings/compaction-model"
        assert c.put(url, json={"name": "missing"}).status_code == 400
        assert c.post("/api/settings/endpoints", json={"name": "archive-ep", "kind": "openai"}).status_code == 200
        assert c.post("/api/settings/models", json={"name": "archive", "endpoint": "archive-ep", "model": "archive-id"}).status_code == 200
        assert c.put(url, json={"name": "archive"}).json()["compaction_model"] == "archive"
        assert load_server_config(server.source)[0].compaction_model == "archive"
        assert c.delete("/api/settings/models/archive").status_code == 400
        assert c.put(url, json={"name": ""}).json()["compaction_model"] is None
        assert load_server_config(server.source)[0].compaction_model == ""
        assert c.delete("/api/settings/models/archive").status_code == 200


def test_the_compaction_model_carries_its_own_effort(tmp_path):
    """`PUT /api/settings/compaction-model` takes `{name, effort}`: a level lands beside the
    model, a bad one is refused untouched, blank clears the key, and Automatic (blank name)
    drops an effort that has no model of its own to belong to."""
    server = make_test_server(tmp_path)
    with TestClient(create_app(server, with_scheduler=False)) as c:
        c.headers["Authorization"] = "Bearer test-token"
        url = "/api/settings/compaction-model"
        assert c.post("/api/settings/endpoints", json={"name": "archive-ep", "kind": "openai"}).status_code == 200
        assert c.post("/api/settings/models", json={"name": "archive", "endpoint": "archive-ep", "model": "archive-id"}).status_code == 200
        r = c.put(url, json={"name": "archive", "effort": "low"})
        assert r.status_code == 200 and r.json()["compaction_effort"] == "low"
        assert load_server_config(server.source)[0].compaction_effort == "low"
        payload = c.get("/api/settings/endpoints").json()
        assert payload["compaction_effort"] == "low"
        assert payload["effort_levels"] == ["low", "medium", "high", "xhigh", "max"]
        assert c.get("/api/settings/models").json()["compaction_effort"] == "low"
        assert c.put(url, json={"name": "archive", "effort": "turbo"}).status_code == 400
        assert load_server_config(server.source)[0].compaction_effort == "low"   # untouched
        assert c.put(url, json={"name": "archive"}).json()["compaction_effort"] is None
        assert load_server_config(server.source)[0].compaction_effort == ""
        c.put(url, json={"name": "archive", "effort": "high"})
        r = c.put(url, json={"name": "", "effort": "high"})        # Automatic: no model, no effort
        assert r.json()["compaction_model"] is None and r.json()["compaction_effort"] is None
        assert load_server_config(server.source)[0].compaction_effort == ""


def test_unknown_config_compaction_model_is_diagnosed(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("compaction_model: missing\n")
    _, problems = load_server_config(path)
    assert "compaction_model: 'missing' is not a catalog model" in problems


@pytest.mark.parametrize(("dedicated", "small", "unavailable", "expected"), [
    ("archive", False, False, "archive"),
    ("archive", True, False, "tool"),
    ("archive", False, True, "tool"),
    ("", False, False, "tool"),
])
def test_archival_selection_keeps_foreground_window(tmp_path, monkeypatch, dedicated, small,
                                                   unavailable, expected):
    main = ModelRef(endpoint="ep", model="main", name="main", context_tokens=20000, max_tokens=1000)
    tool = ModelRef(endpoint="ep", model="tool", name="tool", context_tokens=100000, max_tokens=1000)
    archive = ModelRef(endpoint="ep", model="archive", name="archive",
                       context_tokens=1000 if small else 100000, max_tokens=1000)
    events, selected, windows = [], [], []

    def for_name(name, effort=None):
        assert name == "archive"
        if unavailable:
            raise RuntimeError("unavailable")
        return "archive-endpoint", archive

    ctx = SimpleNamespace(server=SimpleNamespace(compaction_model=dedicated, compaction_effort=""),
        routine=SimpleNamespace(models={}, efforts={}), usage={}, phase="", tokens_remaining=lambda: None,
        stage_coverage=_no_stages,
        registry=SimpleNamespace(for_model=lambda *a: ("tool-endpoint", tool), for_name=for_name),
        transcript=SimpleNamespace(event=lambda kind, data: events.append(data)))
    loop = SimpleNamespace(ctx=ctx, messages=[{"role": "user", "content": "x" * 2000}] * 50,
                           turn_records=[], _last_compact_after=0, _stage_mark=None)
    monkeypatch.setattr(window, "_warn_before_eviction", lambda *a: False)

    def compact(messages, records, cap):
        windows.append(cap)
        return messages[:6] + messages[-24:], {"mode": "digest"}

    monkeypatch.setattr(window, "maybe_compact", compact)
    monkeypatch.setattr(window.archival, "start", lambda loop, middle, ep, ref, turn: selected.append(ref.name))
    window._archive_if_needed(loop, "main-endpoint", main)
    assert selected == [expected]
    # the FOREGROUND model's cap decides the elision — min(0.6 x 20 000, 20 000 - 1 000 output)
    assert windows == [12000]
    if dedicated:
        assert events[-1]["archival_model"] == expected
    else:
        assert "archival_model" not in events[-1]
    assert ("archival_selection_fallback" in events[-1]) == bool(dedicated and (small or unavailable))


def _model(name: str, window_tokens: int, output: int) -> ModelRef:
    return ModelRef(endpoint="ep", model=name, name=name, context_tokens=window_tokens,
                    max_tokens=output)


def _archive(monkeypatch, foreground: ModelRef, for_model) -> tuple[dict, list[str]]:
    """Trip the compaction gate of a run on `foreground` whose tool_call role resolves through
    `for_model`: (the compaction event, the model each archival was started on)."""
    events, selected = [], []
    ctx = SimpleNamespace(
        server=SimpleNamespace(compaction_model=""),
        routine=SimpleNamespace(models={}, efforts={}), usage={}, phase="",
        tokens_remaining=lambda: None, stage_coverage=_no_stages,
        registry=SimpleNamespace(for_model=for_model),
        transcript=SimpleNamespace(event=lambda kind, data: events.append(data)))
    loop = SimpleNamespace(ctx=ctx, messages=[{"role": "user", "content": "x" * 2000}] * 50,
                           turn_records=[], _last_compact_after=0, _stage_mark=None)
    monkeypatch.setattr(window, "_warn_before_eviction", lambda *a: False)
    monkeypatch.setattr(window, "maybe_compact",
                        lambda msgs, *_a: (msgs[:6] + msgs[-24:], {"mode": "digest"}))
    monkeypatch.setattr(window.archival, "start", lambda *a: selected.append(a[3].name))
    window._archive_if_needed(loop, "foreground-endpoint", foreground)
    return events[-1], selected


def test_a_tool_call_candidate_that_cannot_be_resolved_is_reported_not_swallowed(monkeypatch):
    """An archival that lost a candidate must not read like one that never had it."""
    def unresolvable(*_a):
        raise RuntimeError("no tool_call binding")

    main = _model("main", 20_000, 1_000)
    event, selected = _archive(monkeypatch, main, unresolvable)
    # it still archives, on the foreground model, and names the candidate it lost
    assert selected == ["main"]
    assert "tool_call: unavailable" in event["archival_selection_fallback"]
    assert "no tool_call binding" in event["archival_selection_fallback"]


def test_archival_falls_back_to_the_main_model_when_the_tool_window_is_too_small(monkeypatch):
    """Machine work belongs on the cheaper tier, but only if it FITS there: a tool-call model
    whose window cannot hold the middle hands the archive back to the main model."""
    main, tool = _model("main", 20_000, 1_000), _model("tool", 1_000, 500)
    event, selected = _archive(monkeypatch, main, lambda *_a: ("tool-endpoint", tool))
    assert selected == ["main"]
    assert event["archival"] == "background"
    assert "tool: the archival request does not fit" in event["archival_selection_fallback"]


def test_archival_is_skipped_when_no_model_can_hold_the_middle(monkeypatch):
    """Every candidate goes through the `archival_fits` reserve. When none fits, the run keeps
    the deterministic digest and the transcript says so."""
    tiny = _model("tiny", 4_000, 500)
    event, selected = _archive(monkeypatch, tiny, lambda *_a: ("tiny-endpoint", tiny))
    assert selected == []
    assert event["archival"] == "skipped"
    assert "4,000-token window" in event["archival_skipped"]
