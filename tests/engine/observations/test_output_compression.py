"""Command output may be re-encoded to be shorter, only where the exact inverse gives the original
back and the result is smaller. Anything else — an unverified candidate, a compressor that fails, an
original that cannot be saved — leaves the observation as it was without compression, and the
original stays readable from the spill store."""

from __future__ import annotations

import json

import pytest

from rsched.engine.actions.executor import dispatch
from rsched.engine.loop.history import replay_messages
from rsched.engine.observations import capture, lossless, outputs
from rsched.engine.observations.render import format_observation
from rsched.permissions.grantpolicy import GrantPolicy
from util_output_ctx import output_ctx

DATA = json.dumps([{"id": i, "status": "ok", "service": "scheduler"} for i in range(150)])
MINIFIED = json.dumps(json.loads(DATA), separators=(",", ":"))


@pytest.fixture
def ctx(make_routine):
    return output_ctx(make_routine)


def _baseline(ctx, monkeypatch, text: str, err: str) -> dict:
    """The observation with no encoding applied: the capped output and its pointer."""
    with monkeypatch.context() as m:
        m.setattr(capture.lossless, "compress", lambda *_: None)
        obs = capture.command_output(ctx, "sample", text, err, 0)
    return {k: v for k, v in obs.items() if k != "compression"}


@pytest.mark.parametrize(("original", "candidate"), [
    ('["first", {"critical": "middle"}, 42, null, "last"]', '["first", "last"]'),
    ('{"value": 1}', "compact representation"),
    ('{"value": 1}', "{invalid"),
    ('{"value": 1}', '{"value": 1.0}'),
    ('{"value": 1}', '{"value": true}'),
    ('{"value": 9007199254740993}', '{"value": 9007199254740992}'),
    ('{"value": 0.123456789012345678901}', '{"value": 0.123456789012345678902}'),
    ('{"value": -0.0}', '{"value": 0.0}'),
    ('{"value": 1, "value": 2}', '{"value": 2}'),
    ('{"value": 2}', '{"value": 1, "value": 2}'),
    ('{"value": NaN}', '{"value": NaN}'),
    ('{"value": Infinity}', '{"value": Infinity}'),
    ('{"value": -Infinity}', '{"value": -Infinity}'),
    ('{"value": 1e999}', '{"value": 2e999}'),
], ids=["middle-omission", "non-json", "invalid-json", "int-to-float", "int-to-bool",
        "large-int", "precise-decimal", "signed-zero", "duplicate-original",
        "duplicate-candidate", "nan", "infinity", "negative-infinity", "overflow"])
def test_rejects_unverified_json_without_changing_baseline(ctx, monkeypatch, original, candidate):
    """Equal to a JSON reader is not enough: a number's type, precision and sign count, and so do
    duplicate keys."""
    original += " " * 2500   # over the size floor
    baseline = _baseline(ctx, monkeypatch, original, "warning")
    monkeypatch.setattr(capture.lossless, "encode_json", lambda *_: (candidate, False))
    obs = capture.command_output(ctx, "sample", original, "warning", 0)
    assert obs["compression"]["status"] == "fallback"
    assert {k: v for k, v in obs.items() if k != "compression"} == baseline


def test_original_recovery_survives_other_runs_and_replay(ctx, monkeypatch):
    """The original outlives the pruning that later runs do, and a replay words the stored result
    without compressing again."""
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: ("json", MINIFIED))
    obs = {"kind": "util", "name": "sample", "exit": 0,
           **capture.command_output(ctx, "sample", DATA, "unchanged stderr", 0)}
    assert obs["compression"]["status"] == "applied"
    assert obs["stderr"] == "unchanged stderr"
    original = ctx.routine.dir / obs["full_output"]["stdout"]
    assert original.read_text() == DATA
    original_ts = ctx.run_ts
    for i in range(outputs.KEEP_RUNS + 1):
        ctx.run_ts = f"20260910-1200{i:02d}"
        outputs.spill(ctx, f"other-{i}", DATA, "", out_truncated=True, err_truncated=False)
    ctx.run_ts = original_ts
    outputs._prune(ctx.routine.dir / outputs.OUTPUTS_DIR)
    assert original.read_text() == DATA
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: pytest.fail("recompressed"))
    recovered = dispatch({"kind": "read_file", "path": str(original)}, ctx)
    assert DATA in format_observation(recovered)
    messages, _, _ = replay_messages([{"type": "observation", "payload": obs}])
    assert messages[0]["content"] == format_observation(obs)


@pytest.mark.parametrize("result", [DATA, "x" * 9_000],
                         ids=["unchanged-result", "larger-result"])
def test_unusable_or_larger_result_falls_back(ctx, monkeypatch, result):
    """No saving, no encoding."""
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: ("json", result))
    obs = capture.command_output(ctx, "sample", DATA, "", 0)
    assert obs["compression"]["status"] in {"fallback", "unchanged"}
    assert obs["stdout"] == capture.truncate(DATA, keep="head")[0]


@pytest.mark.parametrize("error", [ImportError("missing"), RuntimeError("secret text")])
def test_a_failed_compressor_is_visible_without_leaking(ctx, monkeypatch, error):
    """The error's own text may quote the output, so only the status is told."""
    def fail(*_):
        raise error
    monkeypatch.setattr(capture.lossless, "compress", fail)
    obs = capture.command_output(ctx, "sample", DATA, "", 0)
    assert obs["compression"]["status"] == "fallback"
    assert "secret text" not in json.dumps(obs)


def test_original_save_failure_never_replaces_output(ctx, monkeypatch):
    """An encoding without its original would be the only copy."""
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: ("json", MINIFIED))
    def fail(*_):
        raise OSError("no disk space")
    monkeypatch.setattr(capture, "atomic_write", fail)
    obs = capture.command_output(ctx, "sample", DATA, "", 0)
    assert obs["compression"]["status"] == "fallback"
    assert obs["stdout"] == capture.truncate(DATA, keep="head")[0]


# Mixed values, sized to minify UNDER the observation cap: one still over it keeps the capped head
# and its pointer.
HETEROGENEOUS = json.dumps(["first", {"critical": "middle", "n": 1.0}, None, True,
                            *[f"unique dependency {i} >= {i}.0" for i in range(150)],
                            "last"], indent=2)


@pytest.mark.parametrize("text", [DATA, HETEROGENEOUS], ids=["uniform", "heterogeneous"])
def test_json_is_encoded_losslessly(ctx, text):
    """Minified, and a uniform array of flat objects as a table: either decodes to the original value,
    the middle included."""
    obs = capture.command_output(ctx, "sample", text, "", 0)
    assert obs["compression"]["status"] == "applied"
    assert "minified JSON" in obs["stdout"] and "nothing removed" in obs["stdout"]
    encoded = obs["stdout"].split("\n", 1)[1]
    tabulated = obs["compression"]["kind"] == "json-table"
    assert lossless.decode_json(encoded, tabulated) == json.loads(text)
    assert tabulated == (text == DATA)


@pytest.mark.parametrize(("text", "code"), [(DATA, 1), ("short", 0)],
                         ids=["nonzero-exit", "under-the-size-floor"])
def test_ineligible_output_is_never_compressed(ctx, monkeypatch, text, code):
    """A failure's output is repair material and is shown as it came."""
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: pytest.fail("must bypass"))
    capture.command_output(ctx, "sample", text, "exact", code)


def test_prose_is_never_re_encoded(ctx):
    """There is no lossless encoding for it."""
    prose = "ordinary prose " * 300
    obs = capture.command_output(ctx, "sample", prose, "", 0)
    assert obs["compression"]["status"] == "skipped"
    assert obs["stdout"] == capture.truncate(prose, keep="head")[0]


def test_every_outcome_is_tallied_on_the_run(ctx, monkeypatch):
    """A saving counts only when it was applied; the time counts for every outcome, since a rejected
    attempt cost as much as a kept one."""
    monkeypatch.setattr(capture.lossless, "compress",
                        lambda *_: ("json", MINIFIED))
    applied = capture.command_output(ctx, "sample", DATA, "", 0)
    assert applied["compression"]["status"] == "applied"
    monkeypatch.undo()
    monkeypatch.setattr(capture.lossless, "encode_json", lambda *_: ('["cut"]', False))
    assert capture.command_output(ctx, "sample", DATA, "", 0)["compression"]["status"] == "fallback"
    capture.command_output(ctx, "sample", "short", "", 0)              # ineligible
    tally = ctx.compression_stats
    assert tally["applied"] == 1
    assert tally["fallback"] == 1
    assert tally["skipped"] == 1
    assert tally["tokens_saved"] == applied["compression"]["estimated_tokens_saved"] > 0
    assert tally["ms"] > 0


def test_log_shaped_output_keeps_the_capped_head_and_its_pointer(ctx):
    """No encoding fits a log, so it takes the ordinary way."""
    logs = "\n".join(f"INFO heartbeat healthy worker {i % 3}" for i in range(500))
    obs = capture.command_output(ctx, "logs", logs, "", 0)
    assert obs["compression"]["status"] == "skipped"
    assert obs["stdout"] == capture.truncate(logs, keep="head")[0]


GREP = "\n".join(f"src/rsched/{f}.py:{n}:    value = compute({n})"
                 for f in ("alpha", "beta") for n in range(40))


def test_grep_hits_are_grouped_under_their_file_and_decode_exactly(ctx):
    """The path is said once per file."""
    obs = capture.command_output(ctx, "code-search", GREP, "", 0)
    assert obs["compression"]["status"] == "applied" and obs["compression"]["kind"] == "grep"
    body = obs["stdout"].split("\n", 1)[1]
    assert body.count("src/rsched/alpha.py") == 1
    assert lossless.decode_grep(body) == GREP


@pytest.mark.parametrize("text", [
    GREP + "\n--\nnot a hit",
    "a.py:1:x\n" * 3,
    "\n".join(f"dir/sub/{i}.txt" for i in range(30)),
    "\n".join(f"/abs/path/{i % 3}/file {i}" for i in range(30)),
], ids=["grep-hits-with-separator", "repeated-grep-line", "relative-paths", "absolute-paths"])
def test_every_encoding_round_trips(text):
    """Or declines, when the text is not its shape."""
    for encode, decode in ((lossless.encode_grep, lossless.decode_grep),
                           (lossless.encode_paths, lossless.decode_paths)):
        encoded = encode(text)
        if encoded is not None:
            assert decode(encoded) == text


def test_a_second_original_under_the_same_turn_keeps_the_first(ctx, monkeypatch):
    """A slash command runs under the number of the model's own call."""
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: ("json", MINIFIED))
    first = capture.command_output(ctx, "sample", DATA, "", 0)["full_output"]["stdout"]
    second = capture.command_output(ctx, "sample", DATA + " ", "", 0)["full_output"]["stdout"]
    assert first != second and second.endswith("t7-sample-2.out")
    assert (ctx.routine.dir / first).read_text() == DATA


def test_child_original_is_engine_owned(ctx, monkeypatch):
    """A child run may read it and never write it, where its own directory is the run's."""
    ctx.run_dir = ctx.run_dir / "sub" / "1"
    ctx.run_dir.mkdir(parents=True)
    ctx.routine = ctx.routine.model_copy(update={"dir": ctx.run_dir})
    ctx.depth = 1
    ctx.grants = GrantPolicy()
    monkeypatch.setattr(capture.lossless, "compress", lambda *_: ("json", MINIFIED))
    obs = capture.command_output(ctx, "sample", DATA, "", 0)
    path = obs["full_output"]["stdout"]
    result = dispatch({"kind": "write_file", "path": path, "content": "forged"}, ctx)
    assert "engine-owned" in result["error"]
    read = dispatch({"kind": "read_file", "path": path}, ctx)
    assert DATA in format_observation(read)
