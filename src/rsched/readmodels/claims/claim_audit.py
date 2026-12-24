"""EXECUTION CLAIMS a run makes in its own prose, judged against its own action records.

A run narrates in `say` and `note`, and that narration sometimes asserts an effect — a file
written, a message sent, an image generated — that the canonical action/observation records
hold no invocation for. The narration is not evidence of itself: it is composed before any
observation of the effect exists. This read model puts the two side by side and gives each
claim one of three verdicts:

- `supported` — a recorded INVOCATION of that channel at or before the claiming turn, together
  with its recorded OUTCOME, and the outcome is not a failure. Both halves are required: an
  invocation whose observation never arrived proves an attempt, not an effect.
- `unsupported` — the claim names a channel whose every effect passes through the engine's own
  action loop, and no invocation/outcome pair for it is recorded — or the newest recorded SEND
  it rests on was refused by its transport (`claim_transport`). This is the only verdict that
  weighs against a claim: a missing pair counts only in channels these records fully cover, a
  recorded refusal counts in any channel, because it is a fact these records do hold.
- `uncovered` — the claim names a channel an effect can also take OUTSIDE these records (a
  model's native tool, a host-side send) and no recorded attempt settles it. Nothing can be
  concluded either way, so the row says the records do not observe that channel instead.

WHAT THIS MODULE MAY NEVER SAY. That an execution did not happen. The scheduler's transcript is
a complete record of what the engine dispatched and of nothing else, so a missing record is
evidence about the records, never about the world. `unsupported` is therefore a statement about
THIS evidence (`CHANNELS[...]["coverage"] == FULL`), and every other claim is reported as
uncovered with the coverage limit named in the payload.

WHAT IT KEEPS. Bounded metadata only: the channel, the verdict, the reason, the turn, the
matched invocation's kind and name, and a clipped screened QUOTE of the claiming sentence. No
request body and no credential value — a value carried on a `name=value` pair in prose is
replaced with the house redaction vocabulary (`captured_output.redaction`) before the quote is
clipped, so a screened value cannot survive as a prefix of the clip.

WHY THE REJECTION CHRONOLOGY IS PART OF THE PAYLOAD. The failure this answers came with a
second half: prose that withdrew a claim also denied refusals that had really happened. So every
schema refusal and every rejected call stays here in the order the records hold it, with its
index, read from the records alone. Prose cannot remove a row from it.

SCOPE, stated because it is a limit. One run's own transcript. A child run's records are that
run's, and auditing it means auditing that run. The claim rows are not capped: there is one per
claiming sentence of that run's own prose, and the payload is memoized on the transcript's
fingerprints, so a polling run view re-reads it only when the transcript grew.
"""

from __future__ import annotations

import re
from pathlib import Path

from rsched.core import memo
from rsched.engine.observations.observations import is_failure
from rsched.redaction.captured_output import REDACT_MIN_CHARS, redaction
from rsched.runs.transcript import read_events

from . import claim_transport

#: The verdict vocabulary, in order of how much it concedes to the prose.
VERDICTS = ("supported", "unsupported", "uncovered")

#: Coverage of a channel by these records. FULL: every effect of that channel is dispatched by
#: the engine, so the records are the whole story and a missing pair is a missing invocation.
#: OUTSIDE: the effect can also happen where these records do not reach, which is a limit of the
#: evidence and never a finding about the claim.
FULL, OUTSIDE = "full", "outside"

#: How much of the claiming sentence is kept. Enough to read the claim, far too little to carry
#: a request body.
QUOTE_CHARS = 160
#: The same bound for a refusal's own words.
DETAIL_CHARS = 200

#: How a shortfall the TRANSPORT decided opens: a recorded send the transport refused settles
#: the claim against these records even in a channel they do not cover in full.
REFUSED_LEAD = "the transport refused"

#: The prose fields a run narrates in.
PROSE_FIELDS = ("say", "note")

#: The observation keys that record a call the engine REFUSED or the host rejected.
REJECTION_KEYS = ("rejected", "declined", "declined_secrets")

#: A `name=value` pair in prose whose NAME says the value grants access — the suffix rule
#: `credneedles.SECRET_KEY_RE` applies to config keys, read here over free text. The length floor
#: is the engine's own (`captured_output.REDACT_MIN_CHARS`): masking every short word would
#: corrupt the quote without protecting anything a guess could not reach.
_KEYED_SECRET = re.compile(
    r"\b([A-Za-z][\w-]*(?:key|token|secret|password|passwd|pass|pwd|hash|auth)s?)\b"
    r"\s*[=:]\s*[\"']?([^\s\"',;&]{" + str(REDACT_MIN_CHARS) + r",})", re.IGNORECASE)
#: The password inside a `scheme://user:password@host` value.
_URL_PASSWORD = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s/:@]+:)([^\s/@]+)(@)", re.IGNORECASE)

#: Sentence boundaries, and a negated verb — a run SAYING it did not do a thing claims nothing.
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_NEGATED = re.compile(r"\b(not|never|without|no)\b[^.]{0,16}$", re.IGNORECASE)

#: Each channel: the prose that claims an effect in it, the action kinds and util names that
#: would evidence one, and how fully these records cover it.
CHANNELS: dict[str, dict] = {
    "file": {
        "claim": re.compile(r"\b(wrote|saved|edited|appended|overwrote)\b", re.IGNORECASE),
        "kinds": frozenset({"write_file", "edit_file", "move", "mkdir", "delete"}),
        "names": frozenset(),
        "coverage": FULL,
    },
    "report": {
        "claim": re.compile(r"\b(filed|reported)\b[^.]{0,40}\breport\b", re.IGNORECASE),
        "kinds": frozenset({"report"}),
        "names": frozenset(),
        "coverage": FULL,
    },
    "question": {
        "claim": re.compile(r"\b(asked|put the question|filed a question)\b", re.IGNORECASE),
        "kinds": frozenset({"ask_user"}),
        "names": frozenset(),
        "coverage": FULL,
    },
    "message": {
        "claim": re.compile(r"\b(sent|emailed|posted|notified|messaged|delivered|pinged)\b",
                            re.IGNORECASE),
        "kinds": frozenset({"util"}),
        "names": frozenset({"mail", "discord", "zulip", "ntfy", "telegram", "signal",
                            "whatsapp", "usenet", "android"}),
        "coverage": OUTSIDE,
        "transport": True,          # judged per SEND attempt (readmodels/claims/claim_transport.py)
    },
    "image": {
        "claim": re.compile(
            r"\b(generated|rendered|produced|drew|created)\b[^.]{0,60}"
            r"\b(image|poster|collage|artwork|picture|illustration|thumbnail)\b", re.IGNORECASE),
        "kinds": frozenset({"util", "view_image"}),
        "names": frozenset({"animate", "vectorize", "img-fetch", "vision", "html-render-pdf"}),
        "coverage": OUTSIDE,
    },
    "search": {
        "claim": re.compile(r"\b(searched|googled|looked up)\b", re.IGNORECASE),
        "kinds": frozenset({"websearch", "util"}),
        "names": frozenset({"websearch", "web-request", "code-search"}),
        "coverage": OUTSIDE,
    },
}


def screen(text: str) -> str:
    """`text` with any credential VALUE its prose spells replaced by the house redaction."""
    text = _KEYED_SECRET.sub(lambda m: f"{m.group(1)}={redaction(m.group(1))}", text)
    return _URL_PASSWORD.sub(lambda m: f"{m.group(1)}{redaction('url password')}{m.group(3)}",
                             text)


def _clip(text: str, limit: int) -> str:
    """Screened first, then clipped — so a screened value cannot survive as a prefix."""
    screened = " ".join(screen(text).split())
    return screened if len(screened) <= limit else screened[:limit] + "\u2026"


def _matches(channel: dict, inv: dict) -> bool:
    if inv["kind"] not in channel["kinds"]:
        return False
    if channel.get("transport") and not claim_transport.is_send(inv.get("args")):
        return False                # a `mail read` is not evidence that anything was sent
    return not channel["names"] or inv["name"] in channel["names"]


def _rejection_detail(key: str, value: object) -> str:
    """One rejection's detail, in the words the rest of this console already uses for it.

    A DECLINED secret request is COUNTED, never named: the transcript renders "declined for 2
    secrets" and `tests/ui/test_transcript_events.py` asserts the names are absent from the
    page. A read model that handed the raw list to a renderer would put them back on it, which
    is why the narrowing is here rather than in the card — every reader of this payload gets it.
    A PENDING request is different and is named on purpose: the operator is being asked to
    approve that exact key, so the name is the question.
    """
    if key == "declined_secrets" and isinstance(value, (list, tuple, set)):
        return f"{len(value)} secrets"
    return _clip(str(value), DETAIL_CHARS)


def _records(run_dir: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """(claims-bearing prose, invocation records, rejection records) from one transcript.

    An invocation is an `assistant_action` the engine accepted; its OUTCOME is the observation
    recorded for the same turn and kind. The three lists keep the records' own order.
    """
    events, _ = read_events(run_dir / "transcript.jsonl")
    prose: list[dict] = []
    invocations: list[dict] = []
    outcomes: dict[tuple[int, str], dict] = {}
    rejections: list[dict] = []
    for ev in events:
        raw = ev.get("payload")
        payload: dict = raw if isinstance(raw, dict) else {}
        turn = int(ev.get("turn") or 0)
        kind = str(payload.get("kind") or "")
        if ev.get("type") == "assistant_action":
            invocations.append({"turn": turn, "kind": kind,
                                "name": str(payload.get("name") or ""),
                                "args": payload.get("args")})   # read here, never served
            prose.extend({"turn": turn, "field": field, "text": str(payload[field])}
                         for field in PROSE_FIELDS if payload.get(field))
        elif ev.get("type") == "observation":
            outcomes.setdefault((turn, kind), payload)
            rejections.extend({"turn": turn, "event": key,
                               "detail": _rejection_detail(key, payload[key])}
                              for key in REJECTION_KEYS if payload.get(key))
        elif ev.get("type") == "refusal":
            detail = payload.get("detail") or payload.get("reason") or payload.get("message")
            rejections.append({"turn": turn, "event": "refusal",
                               "detail": _clip(str(detail or ""), DETAIL_CHARS)})
    for inv in invocations:
        inv["outcome"] = outcomes.get((inv["turn"], inv["kind"]))
    return prose, invocations, rejections


def _support(channel: dict, invocations: list[dict], upto: int,
             consumed: set[int]) -> tuple[dict | None, str]:
    """The newest UNCONSUMED invocation of this channel at or before turn `upto`, and what it
    proves.

    The reason is empty exactly when the pair is complete — an invocation WITH a recorded,
    non-failing outcome. An attempt whose observation never arrived, and one whose observation
    recorded a failure, are both named for what they are rather than counted as support.

    One recorded pair is evidence for ONE claim, which is why the caller passes what earlier
    claims already spent: narration that asserts several effects while the records hold a single
    call is the shape this instrument exists to separate, and evidence that could be re-counted
    would read every repetition of a claim as separately proven.
    """
    seen = [(i, inv) for i, inv in enumerate(invocations)
            if i not in consumed and inv["turn"] <= upto
            and _matches(channel, inv)]
    if not seen:
        return None, ("no invocation of this channel is recorded at or before this turn that is "
                      "not already accounted for by an earlier claim")
    index, inv = seen[-1]
    if channel.get("transport"):
        state, why = claim_transport.outcome(inv["outcome"])
        if state == claim_transport.REFUSED:
            return inv, (f"{REFUSED_LEAD} the {inv['name']} send at turn {inv['turn']} "
                         f"({_clip(why, DETAIL_CHARS)})")
    if inv["outcome"] is None:
        return inv, (f"the {inv['kind']} invocation at turn {inv['turn']} has no recorded "
                     f"outcome, so it evidences an attempt rather than an effect")
    if is_failure(inv["outcome"]):
        return inv, (f"the recorded outcome of the {inv['kind']} invocation at turn "
                     f"{inv['turn']} is a failure")
    consumed.add(index)
    return inv, ""


def _claim_rows(prose: list[dict], invocations: list[dict]) -> list[dict]:
    rows: list[dict] = []
    consumed: set[int] = set()
    for item in prose:
        for sentence in _SENTENCES.split(item["text"]):
            for name, channel in CHANNELS.items():
                hit = channel["claim"].search(sentence)
                if hit is None or _NEGATED.search(sentence[:hit.start()]):
                    continue
                inv, shortfall = _support(channel, invocations, item["turn"], consumed)
                if inv is not None and not shortfall:
                    verdict, reason = "supported", (
                        f"a {inv['kind']} invocation at turn {inv['turn']} and its recorded "
                        f"outcome evidence this claim")
                elif channel["coverage"] == FULL or shortfall.startswith(REFUSED_LEAD):
                    verdict, reason = "unsupported", (
                        f"{shortfall}; these records cover every effect in this channel, so the "
                        f"claim stands on the prose alone")
                else:
                    verdict, reason = "uncovered", (
                        f"{shortfall}, and these records do not observe this channel in full — "
                        f"an effect here can also be reached outside them, so this evidence "
                        f"settles nothing either way")
                rows.append({
                    "turn": item["turn"], "field": item["field"], "channel": name,
                    "verdict": verdict, "reason": reason,
                    "quote": _clip(sentence, QUOTE_CHARS),
                    "evidence": ({"turn": inv["turn"], "kind": inv["kind"], "name": inv["name"]}
                                 if verdict == "supported" and inv else {}),
                })
    return rows


def coverage() -> dict:
    """What these records can and cannot settle — stated in the payload, not left to the reader.

    A channel is covered when the engine dispatches every effect in it; the rest are named as
    the limit they are, which is why a claim about one of them is reported as uncovered.
    """
    covered = sorted(n for n, c in CHANNELS.items() if c["coverage"] == FULL)
    outside = sorted(n for n, c in CHANNELS.items() if c["coverage"] == OUTSIDE)
    return {
        "covered": covered,
        "uncovered": outside,
        "scope": "this run's own transcript; a child run's records are audited as that run",
        "statement": (
            f"These records are the engine's dispatch log: they cover {', '.join(covered)} "
            f"effects in full, and a claim about {', '.join(outside)} can also be true on a "
            f"channel they never see, so such a claim is reported as uncovered and left open."),
    }


def audit(run_dir: Path) -> dict:
    """One run's execution claims, its rejection chronology and the coverage limits.

    Memoized behind the run tree's transcript fingerprints like every other run-scoped read
    model, and SHARED: the payload is read, never mutated.
    """
    return memo.memoized_shared(f"claim-audit:{run_dir}", memo.transcript_paths(run_dir),
                                lambda: _audit(run_dir))


def _audit(run_dir: Path) -> dict:
    prose, invocations, rejections = _records(Path(run_dir))
    claims = _claim_rows(prose, invocations)
    for index, row in enumerate(rejections):
        row["index"] = index
    counts = {verdict: sum(1 for row in claims if row["verdict"] == verdict)
              for verdict in VERDICTS}
    counts["rejections"] = len(rejections)
    # How much was READ, beside what was found: a payload with no claims is the healthy state
    # on most runs, and without these two numbers it reads the same as a reader that parsed
    # nothing — which is how an audit of an unreadable transcript passes for a clean bill.
    records = {"prose": len(prose), "invocations": len(invocations)}
    return {"run": Path(run_dir).name, "claims": claims, "rejections": rejections,
            "coverage": coverage(), "counts": counts, "records": records}
