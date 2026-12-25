"""Observations of RETIRED kinds (`engine/actions/retiredkinds.RETIRED`), which no action can
produce any more.

Their records are replayed by a resumed leg, found by past-run search and opened in the console
for as long as transcripts exist, so these renderers are permanent and keep the original words.
"""

from __future__ import annotations


def llm(obs: dict) -> str:
    """A recorded one-shot model call: its reply, or its failure."""
    if err := obs.get("error"):
        return f"OBSERVATION (llm subcall FAILED): {err}"
    return f"OBSERVATION (llm reply):\n{obs['reply']}"


def decide(obs: dict) -> str:
    """A recorded decision: one line per question, or its failure."""
    if err := obs.get("error"):
        return f"OBSERVATION (decide FAILED): {err}"
    images = sum(1 for f in obs.get("files") or [] if f.get("as") == "image")
    over = f" over {images} image{'s' if images != 1 else ''}" if images else ""
    head = f"OBSERVATION (decide · {obs.get('model')}{over}):"
    return "\n".join([head, *(_decide_line(a) for a in obs.get("answers") or [])])


def _decide_line(a: dict) -> str:
    """One answer of a recorded `decide` observation."""
    if a.get("refused"):
        return f"- {a['name']}: REFUSED by the model — no answer to this question"
    probs = a.get("probabilities") or {}
    if a["type"] == "yes_no":
        return f"- {a['name']}: P(yes) = {a['probability']:.3f}"
    spread = " · ".join(f"{k} {v:.3f}" for k, v in probs.items())
    conf = f", confidence {a['confidence']:.2f}" if a.get("confidence") is not None else ""
    if a["type"] == "choice":
        return f"- {a['name']}: {a['choice']}{conf} — {spread}"
    levels = " · ".join(f"[{i}] {k} {v:.3f}" for i, (k, v) in enumerate(probs.items()))
    return (f"- {a['name']}: score {a['score']:.2f} on 0..{max(len(probs) - 1, 1)}{conf} — "
            f"{levels}")


#: Retired kind -> its renderer.
RENDERERS = {"llm": llm, "decide": decide}
