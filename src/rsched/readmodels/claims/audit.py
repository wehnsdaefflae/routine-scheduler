"""The EXECUTION CLAIMS a run makes in its own prose, judged against its own action records.

A run's `say` and `note` are written before the effect they describe has been observed, so they
are not evidence of it. Each claimed effect gets one of `VERDICTS` from one run's own transcript
(a child is audited as its own run). THIS MODULE MAY NEVER SAY that an effect did not happen: a
missing record is evidence about the records, never about the world. The payload keeps bounded
metadata only — no request body, no call arguments and no credential value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from rsched.core import memo
from rsched.engine.observations.outcome import is_failure
from rsched.redaction.marker import REDACT_MIN_CHARS, redaction
from rsched.redaction.needles import URL_PASSWORD_RE
from rsched.runs.transcript import is_performed, read_events

from . import transport

#: `supported` — a recorded invocation in the claim's channel, at or before the claiming turn,
#: TOGETHER with its recorded, non-failing outcome. `unsupported` — no such pair in a channel
#: these records cover in full, or a send its transport refused, which counts in any channel
#: because the records do hold it. `uncovered` — no such pair, in a channel an effect can also
#: take outside these records: nothing is concluded either way.
VERDICTS = ("supported", "unsupported", "uncovered")

#: How much of the claiming sentence is kept: enough to read the claim, far too little to carry
#: a request body.
QUOTE_CHARS = 160
#: The same bound for a refusal's own words.
DETAIL_CHARS = 200

#: The prose fields a run narrates in.
PROSE_FIELDS = ("say", "note")

#: The observation keys that record a call the engine REFUSED or the host rejected.
REJECTION_KEYS = ("rejected", "declined", "declined_secrets")

#: A `name=value` pair in prose whose NAME says the value grants access. The length floor is
#: every screening seam's own: masking each short word would corrupt the quote and protect
#: nothing.
_KEYED_SECRET = re.compile(
    r"\b([A-Za-z][\w-]*(?:key|token|secret|password|passwd|pass|pwd|hash|auth)s?)\b"
    r"\s*[=:]\s*[\"']?([^\s\"',;&]{" + str(REDACT_MIN_CHARS) + r",})", re.IGNORECASE)

_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
#: A negation just before the verb: a run SAYING it did not do a thing claims nothing.
_NEGATED = re.compile(r"\b(not|never|without|no)\b[^.]{0,16}$", re.IGNORECASE)


@dataclass
class Invocation:
    """One action the engine accepted, and the observation recorded for it, if any."""

    turn: int
    kind: str
    name: str
    args: object                    # read to judge a send, never served
    outcome: dict | None = None


@dataclass(frozen=True)
class Channel:
    """One way an effect can happen: the prose that claims it and the calls that evidence it."""

    claim: re.Pattern[str]
    #: The action kinds that are this effect whatever they name.
    kinds: frozenset[str] = frozenset()
    #: The utils that have this effect.
    utils: frozenset[str] = frozenset()
    #: Whether the engine dispatches EVERY effect in this channel, so that a missing record is a
    #: missing invocation. False is a limit of the evidence, never a finding about a claim.
    covered: bool = False
    #: Whether only a SEND evidences the effect, and its transport may have refused it.
    sends: bool = False

    def evidenced_by(self, call: Invocation) -> bool:
        """Is this call an attempt at the channel's effect?"""
        if self.sends and not transport.is_send(call.args):
            return False
        return call.kind in self.kinds or (call.kind == "util" and call.name in self.utils)


def _words(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


CHANNELS: dict[str, Channel] = {
    "file": Channel(
        _words(r"\b(wrote|saved|edited|appended|overwrote)\b"),
        kinds=frozenset({"write_file", "edit_file", "move", "mkdir", "delete"}), covered=True),
    "report": Channel(
        _words(r"\b(filed|reported)\b[^.]{0,40}\breport\b"),
        kinds=frozenset({"report"}), covered=True),
    "question": Channel(
        _words(r"\b(asked|put the question|filed a question)\b"),
        kinds=frozenset({"ask_user"}), covered=True),
    "message": Channel(
        _words(r"\b(sent|emailed|posted|notified|messaged|delivered|pinged)\b"),
        utils=frozenset({"mail", "discord", "zulip", "ntfy", "telegram", "signal", "whatsapp",
                         "usenet", "android"}), sends=True),
    "image": Channel(
        _words(r"\b(generated|rendered|produced|drew|created)\b[^.]{0,60}"
               r"\b(image|poster|collage|artwork|picture|illustration|thumbnail)\b"),
        utils=frozenset({"animate", "vectorize", "img-fetch", "vision", "html-render-pdf"})),
    "search": Channel(
        _words(r"\b(searched|googled|looked up)\b"),
        utils=frozenset({"websearch", "web-request", "code-search"})),
}


def screen(text: str) -> str:
    """`text` with any credential VALUE its prose spells replaced by the house redaction."""
    text = _KEYED_SECRET.sub(lambda m: f"{m.group(1)}={redaction(m.group(1))}", text)
    return URL_PASSWORD_RE.sub(lambda m: f"{m.group(1)}{redaction('url password')}{m.group(3)}",
                               text)


def _clip(text: str, limit: int) -> str:
    """Screened first, then clipped — so a screened value cannot survive as a prefix."""
    screened = " ".join(screen(text).split())
    return screened if len(screened) <= limit else screened[:limit] + "…"


def _rejection_detail(key: str, value: object) -> str:
    """A rejection in its own words — except a DECLINED secret request, which is counted and
    never named: the names are a credential inventory, and narrowing here covers every reader.
    """
    if key == "declined_secrets" and isinstance(value, (list, tuple, set)):
        return f"{len(value)} secrets"
    return _clip(str(value), DETAIL_CHARS)


@dataclass(frozen=True)
class _Prose:
    call: Invocation                # the action this prose rode on
    field: str
    text: str


def _records(run_dir: Path) -> tuple[list[_Prose], list[Invocation], list[dict]]:
    """(claims-bearing prose, invocations, rejection rows) of one transcript, each in the order
    the records hold it.

    Several actions can share a turn (a chain, a free retry), so an observation is the outcome
    of the newest call of its turn and kind that has none yet.
    """
    events, _ = read_events(run_dir / "transcript.jsonl")
    prose: list[_Prose] = []
    invocations: list[Invocation] = []
    open_calls: dict[tuple[int, str], Invocation] = {}
    rejections: list[dict] = []
    for ev in events:
        raw = ev.get("payload")
        payload: dict = raw if isinstance(raw, dict) else {}
        turn = int(ev.get("turn") or 0)
        kind = str(payload.get("kind") or "")
        if ev.get("type") == "assistant_action":
            call = Invocation(turn, kind, str(payload.get("name") or ""), payload.get("args"))
            invocations.append(call)
            open_calls[turn, kind] = call
            prose.extend(_Prose(call, field, str(payload[field]))
                         for field in PROSE_FIELDS if payload.get(field))
        elif ev.get("type") == "observation" and not is_performed(payload):
            if (observed := open_calls.pop((turn, kind), None)) is not None:
                observed.outcome = payload
            rejections.extend({"turn": turn, "event": key,
                               "detail": _rejection_detail(key, payload[key])}
                              for key in REJECTION_KEYS if payload.get(key))
        elif ev.get("type") == "refusal":
            detail = payload.get("detail") or payload.get("reason") or payload.get("message")
            rejections.append({"turn": turn, "event": "refusal",
                               "detail": _clip(str(detail or ""), DETAIL_CHARS)})
    return prose, invocations, [{**row, "index": i} for i, row in enumerate(rejections)]


def _judge(channel: Channel, call: Invocation | None) -> tuple[str, str]:
    """(verdict, reason) for a claim resting on `call`, None when no attempt is left for it."""
    refused = ""
    if call is None:
        shortfall = ("no invocation of this channel is recorded at or before this turn that is "
                     "not already accounted for by an earlier claim")
    elif call.outcome is None:
        shortfall = (f"the {call.kind} invocation at turn {call.turn} has no recorded outcome, "
                     f"so it evidences an attempt rather than an effect")
    elif channel.sends and (refused := transport.refusal(call.outcome)):
        shortfall = (f"the transport refused the {call.name} send at turn {call.turn} "
                     f"({_clip(refused, DETAIL_CHARS)})")
    elif is_failure(call.outcome):
        shortfall = (f"the recorded outcome of the {call.kind} invocation at turn {call.turn} "
                     f"is a failure")
    else:
        return "supported", (f"a {call.kind} invocation at turn {call.turn} and its recorded "
                             f"outcome evidence this claim")
    if channel.covered:
        return "unsupported", (f"{shortfall}; these records cover every effect in this channel, "
                               f"so the claim stands on the prose alone")
    if refused:
        return "unsupported", (f"{shortfall}; these records hold that refusal, so the claim "
                               f"stands on the prose alone")
    return "uncovered", (f"{shortfall}, and these records do not observe this channel in full — "
                         f"an effect here can also be reached outside them, so this evidence "
                         f"settles nothing either way")


def _attempt(channel: Channel, claimed: Invocation,
             unspent: list[Invocation]) -> Invocation | None:
    """The attempt a claim rests on: the call it rode on when that is one, else the newest at or
    before its turn. A chain runs several calls in one turn, so the newest alone would judge a
    claim by a later call it says nothing about.
    """
    attempts = [call for call in unspent
                if call.turn <= claimed.turn and channel.evidenced_by(call)]
    if any(call is claimed for call in attempts):
        return claimed
    return attempts[-1] if attempts else None


def _claim_rows(prose: list[_Prose], invocations: list[Invocation]) -> list[dict]:
    """One row per claiming sentence and channel. A recorded pair supports ONE claim, or every
    repetition of a claim would read as separately proven.
    """
    rows: list[dict] = []
    unspent = list(invocations)
    for item in prose:
        for sentence in _SENTENCES.split(item.text):
            for name, channel in CHANNELS.items():
                hit = channel.claim.search(sentence)
                if hit is None or _NEGATED.search(sentence[:hit.start()]):
                    continue
                call = _attempt(channel, item.call, unspent)
                verdict, reason = _judge(channel, call)
                evidence: dict = {}
                if call is not None and verdict == "supported":
                    evidence = {"turn": call.turn, "kind": call.kind, "name": call.name}
                    unspent = [other for other in unspent if other is not call]
                rows.append({"turn": item.call.turn, "field": item.field, "channel": name,
                             "verdict": verdict, "reason": reason,
                             "quote": _clip(sentence, QUOTE_CHARS), "evidence": evidence})
    return rows


def coverage() -> dict:
    """What these records can and cannot settle — stated in the payload, not left to the reader."""
    covered = sorted(name for name, channel in CHANNELS.items() if channel.covered)
    outside = sorted(name for name, channel in CHANNELS.items() if not channel.covered)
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

    The chronology comes from the records alone, so later prose that denies a refusal cannot
    remove its row. `records` says how much was READ: a payload with no claims is the healthy
    state, and must not look like a reader that parsed nothing. Memoized and SHARED — never
    mutate it.
    """
    return memo.memoized_shared(f"claim-audit:{run_dir}", memo.transcript_paths(run_dir),
                                lambda: _audit(run_dir))


def _audit(run_dir: Path) -> dict:
    prose, invocations, rejections = _records(run_dir)
    claims = _claim_rows(prose, invocations)
    counts = {verdict: sum(1 for row in claims if row["verdict"] == verdict)
              for verdict in VERDICTS}
    return {"run": run_dir.name, "claims": claims, "rejections": rejections,
            "coverage": coverage(), "counts": {**counts, "rejections": len(rejections)},
            "records": {"prose": len(prose), "invocations": len(invocations)}}
