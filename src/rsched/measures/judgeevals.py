"""The JUDGE EVAL SET — past claim-judge calls, a person's label on each, and what a judge model
scored on them (D259 item 2). Under `.control/judge-evals/`, because a case holds transcript
text and never belongs in the repo.

- `cases.jsonl` — one row per objection the claim judge made (`engine/finish/judgecases.py`), added
by
  `collect` and never rewritten: a case is a fact about a past run.
- `labels.jsonl` — who was RIGHT, as a person reads the case: `judge` (the claim was not met),
  `run` (it was, and the objection was wrong) or `unclear`. Append-only; the newest label of a
  case is its label, so a change of mind is a later row.
- `scores.jsonl` — one row per scoring of a model over the labelled cases (`cli_judgeevals`),
  so `rsched validate` can say whether the model a routine judges with has passed.

A model PASSES when it agrees with the person on at least `PASS_AGREEMENT` of the cases they
labelled `judge` or `run`, over at least `MIN_LABELLED` of them — fewer is no measurement.
"""

from __future__ import annotations

from pathlib import Path

from rsched.core.ids import now_iso
from rsched.core.paths import append_jsonl, read_jsonl

HOME = Path(".control") / "judge-evals"
LABELS = ("judge", "run", "unclear")
PASS_AGREEMENT = 0.8
MIN_LABELLED = 10


def _path(routines_home: Path, name: str) -> Path:
    return routines_home / HOME / name


def read_cases(routines_home: Path) -> list[dict]:
    return read_jsonl(_path(routines_home, "cases.jsonl"))


def add_cases(routines_home: Path, cases: list[dict]) -> int:
    """Append the cases not yet in the set; returns how many were new."""
    known = {c.get("id") for c in read_cases(routines_home)}
    fresh = [c for c in cases if c.get("id") not in known]
    for case in fresh:
        append_jsonl(_path(routines_home, "cases.jsonl"), case)
    return len(fresh)


def labels(routines_home: Path) -> dict[str, dict]:
    """Each case's CURRENT label — its newest row."""
    out: dict[str, dict] = {}
    for row in read_jsonl(_path(routines_home, "labels.jsonl")):
        if isinstance(row.get("case"), str) and row.get("label") in LABELS:
            out[row["case"]] = row
    return out


def label(routines_home: Path, case_id: str, verdict: str, note: str = "") -> dict:
    """Record a person's reading of one case. Raises ValueError for an unknown case or label."""
    if verdict not in LABELS:
        raise ValueError(f"label {verdict!r} is not one of {', '.join(LABELS)}")
    if case_id not in {c.get("id") for c in read_cases(routines_home)}:
        raise ValueError(f"no case {case_id!r} in the judge eval set")
    row = {"case": case_id, "label": verdict, "note": note.strip(), "ts": now_iso()}
    append_jsonl(_path(routines_home, "labels.jsonl"), row)
    return row


def score(answers: dict[str, bool], labelled: dict[str, dict]) -> dict:
    """How a model's answers (`case id -> supported?`) agree with the person's labels: a `judge`
    label wants the claim refuted, a `run` label wants it supported, `unclear` counts nowhere.
    """
    decisive = {cid: row["label"] for cid, row in labelled.items()
                if row["label"] in ("judge", "run") and cid in answers}
    agreed = sum(1 for cid, who in decisive.items() if answers[cid] == (who == "run"))
    n = len(decisive)
    agreement = agreed / n if n else 0.0
    return {"labelled": n, "agreed": agreed, "agreement": round(agreement, 3),
            "passed": n >= MIN_LABELLED and agreement >= PASS_AGREEMENT}


def record_score(routines_home: Path, model: str, result: dict) -> dict:
    row = {"model": model, "ts": now_iso(), **result}
    append_jsonl(_path(routines_home, "scores.jsonl"), row)
    return row


def read_scores(routines_home: Path) -> list[dict]:
    return read_jsonl(_path(routines_home, "scores.jsonl"))


def latest_score(routines_home: Path, model: str) -> dict | None:
    """The newest scoring of `model`, or None when it was never scored."""
    rows = [r for r in read_scores(routines_home) if r.get("model") == model]
    return rows[-1] if rows else None
