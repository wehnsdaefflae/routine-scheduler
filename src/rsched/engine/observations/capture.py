"""The result fields every finished command's observation starts from: its capped streams, the
pointer to the full output, and LOSSLESS compression of a large successful stdout.

Compression is plain engine behaviour, not a setting: an encoding is used only when it is smaller
and its exact inverse gives back the output (`lossless.compress`). The original is saved first,
and the transcript keeps the preview the model read, so a replay never compresses.
"""

from __future__ import annotations

import time

from rsched.core.paths import atomic_write
from rsched.engine.loop.run_context import RunContext

from . import lossless, outputs
from .truncation import OBS_CAP_CHARS, truncate

#: A stdout shorter than this is shown as it is.
MIN_CHARS = 2_000


def command_output(ctx: RunContext, name: str, out: str, err: str, code: int) -> dict:
    """The capped output of one command, its stdout compressed when that makes the whole
    observation smaller. Each outcome is tallied on the run for its usage record.
    """
    stdout, trunc_out = truncate(out, keep="head")
    stderr, trunc_err = truncate(err, cap=OBS_CAP_CHARS if code != 0 else 2_000)
    obs: dict = {"stdout": stdout, "stderr": stderr, "truncated": trunc_out or trunc_err}
    capture_cut = {key: True for key, text in (("stdout", out), ("stderr", err))
                   if getattr(text, "capture_truncated", False)}
    if capture_cut:
        obs["capture_truncated"] = capture_cut
    if pointer := outputs.spill(ctx, name, out, err,
                                out_truncated=trunc_out, err_truncated=trunc_err):
        obs["full_output"] = pointer
    if not capture_cut:   # an incomplete capture has no original to be lossless about
        obs["compression"] = _compress_stdout(ctx, name, out, code, obs, trunc_err=trunc_err)
        ctx.note_compression(obs["compression"])
    return obs


def _compress_stdout(ctx: RunContext, name: str, out: str, code: int, obs: dict, *,
                     trunc_err: bool) -> dict:
    """Replace `obs`'s stdout by a verified smaller preview when there is one, and return what
    happened (`status`, `reason`, sizes, time). Any failure leaves `obs` as it was.
    """
    metrics: dict = {"status": "skipped", "input_chars": len(out)}
    if code != 0 or len(out) < MIN_CHARS:
        metrics["reason"] = "failed command or small output"
        return metrics
    started = time.monotonic()
    try:
        found = lossless.compress(out)
        if found is None:
            metrics["reason"] = "no lossless encoding fits this output"
        else:
            _apply(ctx, name, out, found, obs, metrics, trunc_err=trunc_err)
    except Exception as exc:
        # the type only: an exception's text may echo sensitive command output
        metrics.update(status="fallback", reason=type(exc).__name__)
    metrics["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
    return metrics


def _apply(ctx: RunContext, name: str, out: str, found: tuple[str, str], obs: dict,
           metrics: dict, *, trunc_err: bool) -> None:
    """Put the encoded stdout into `obs` when it fits whole and beats the capped preview, label
    and pointer included. The original goes under this run's own `runs/<ts>/outputs/`, out of the
    spill store's pruning.
    """
    kind, encoded = found
    candidate = f"{lossless.LABELS[kind]}\n{encoded}"
    rel = outputs.unused_name(ctx.routine.dir / "runs" / ctx.run_ts / "outputs"
                              / f"t{ctx.turn}-{name}.out").relative_to(ctx.routine.dir)
    capped = obs.get("full_output")
    pointer = {**(capped or {}), "stdout": str(rel), "stdout_chars": len(out)}
    baseline_size = len(obs["stdout"]) + (len(outputs.pointer_line(capped)) if capped else 0)
    candidate_size = len(candidate) + len(outputs.pointer_line(pointer))
    metrics.update(kind=kind, candidate_chars=candidate_size, baseline_chars=baseline_size,
                   estimated_tokens_saved=max(0, (baseline_size - candidate_size) // 4))
    if len(candidate) > OBS_CAP_CHARS or candidate_size >= baseline_size:
        metrics.update(status="unchanged", reason="no smaller complete preview")
        return
    # saving must succeed BEFORE the evidence in the observation is replaced
    atomic_write(ctx.routine.dir / rel, out)
    obs.update(stdout=candidate, full_output=pointer, truncated=trunc_err)
    metrics["status"] = "applied"
