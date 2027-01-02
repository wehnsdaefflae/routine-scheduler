"""The `ask_user` action's GRAMMAR: one question, or a batch of them, each with its optional proof.

An `ask_user` carries EITHER one question and its fields OR a `questions` list whose entries carry
those fields for themselves — never both, or the applier would have to pick one silently. A card
offering a CHOICE must also recommend one: the refusal and the per-turn contract say so in the
same words. What a PROOF may name is `messages/proofs.py`'s vocabulary; which predicates the
instance can check is `messages/proofcheck.py`'s.
"""

from __future__ import annotations

from rsched.messages import proofcheck, proofs

#: A question's pick-one list — held here, where the refusal can say why.
ASK_OPTIONS_MAX = 5
#: Below this many options there is nothing to recommend BETWEEN.
ASK_RECOMMEND_FROM = 2
#: Questions one action may ask at once — the schema's `maxItems`, restated where enforced.
ASK_QUESTIONS_MAX = 16
#: What a recommendation READS like: one stem per LANGUAGE cards are written in, since a card
#: takes its reader's. Never a near-synonym — "suggest" would admit prose that states no choice,
#: and the refusal could no longer name the exact line to write.
_RECOMMEND = ("recommend", "empfehl", "empfohlen")
#: The fields that belong to a QUESTION: on the action for a single ask, on each entry of a batch.
PER_QUESTION = ("options", "default", "request", "config_patch", "blocks_work", "proof",
                "supersedes")
_ITEM_FIELDS = frozenset({"question", *PER_QUESTION})
#: The one proof predicate whose evidence is the decision's own `config_patch`.
_NEEDS_PATCH = "config_patch_live"


def field_problems(obj: dict) -> list[str]:
    """Every problem with this ask_user's shape — the single form, or the batch."""
    batch = obj.get("questions")
    single = str(obj.get("question") or "").strip()
    if batch is None:
        problems = [] if single else [
            ("kind=ask_user requires a non-empty 'question' field, or "
             "'questions' (several questions in one action, each with its own)")]
        return [*problems, *_choice_problems(single, obj.get("options"), "kind=ask_user"),
                *_proof_problems(obj, "kind=ask_user")]
    problems = []
    if single:
        problems.append("kind=ask_user takes 'question' (one question) or 'questions' "
                        "(several in one action), not both — put the single one in the list")
    # Truthiness, not presence: a constrained decoder emits other kinds' fields as empty
    # strings / false / null (see `validate.normalize_action`).
    if riding := [f for f in PER_QUESTION if obj.get(f)]:
        problems.append(f"kind=ask_user: {riding} belong to EACH question when you pass "
                        "'questions' — move them into the entries they are about")
    if not isinstance(batch, list) or not 1 <= len(batch) <= ASK_QUESTIONS_MAX:
        problems.append(f"kind=ask_user: 'questions' must list 1-{ASK_QUESTIONS_MAX} questions")
        return problems
    if str(obj.get("mode") or "") == "blocking":
        problems.append("kind=ask_user: a 'questions' batch is always filed and you carry on — "
                        "mode 'blocking' parks the run on ONE answer, which cannot mean "
                        "anything for several. Drop 'mode', and mark the questions that stop "
                        "your work with 'blocks_work' instead")
    for i, spec in enumerate(batch):
        problems += _item_problems(spec, f"kind=ask_user questions[{i}]")
    return problems


def _item_problems(spec: object, where: str) -> list[str]:
    """One question of a batch. The transport schema leaves an entry's own shape open, so the
    types the single form gets from it are checked here.
    """
    if not isinstance(spec, dict):
        return [f"{where} must be an object with its own 'question'"]
    problems: list[str] = []
    question = str(spec.get("question") or "")
    if not question.strip():
        problems.append(f"{where} needs a non-empty 'question' — what you are asking, "
                        "self-contained")
    options = spec.get("options")
    if options is not None and (not isinstance(options, list)
                                or not all(isinstance(o, str) and o.strip() for o in options)):
        problems.append(f"{where}: 'options' must be a list of non-empty pick-one choices")
        problems += _unrecommended(question, options, where)
    else:
        problems += _choice_problems(question, options, where)
    if (patch := spec.get("config_patch")) is not None and not isinstance(patch, dict):
        problems.append(f"{where}: 'config_patch' is the PATCH body as an object")
    problems += _proof_problems(spec, where)
    if unknown := sorted(set(spec) - _ITEM_FIELDS):
        problems.append(f"{where}: unknown field(s) {unknown} — a question carries "
                        f"'question' and {list(PER_QUESTION)}")
    return problems


def _choice_problems(question: str, options: list | None, where: str) -> list[str]:
    """What is wrong with the CHOICE a question offers: too long a list, or no recommendation."""
    problems = _unrecommended(question, options, where)
    if len(options or []) > ASK_OPTIONS_MAX:
        problems.insert(0, f"{where}: at most {ASK_OPTIONS_MAX} 'options' — a longer list is a "
                           "question to rephrase, not a menu")
    return problems


def _unrecommended(question: str, options: object, where: str) -> list[str]:
    """The refusal of a card that offers a choice and recommends none, naming the missing line
    and the one field it is read in: a recommendation written anywhere else is not seen.
    """
    picks = options if isinstance(options, list) else []
    asked = question.lower()
    if len(picks) < ASK_RECOMMEND_FROM or any(stem in asked for stem in _RECOMMEND):
        return []
    return [(f"{where}: a card with {len(picks)} options must RECOMMEND one — the line is "
             "missing from `question`, the one field it is read in: an option's label or a "
             "field of its own does not count. End the question with it, in the word itself "
             "(\"I recommend …\", in the card's language), naming the one you recommend, its "
             "single reason and the runner-up's cost. Without it the reader is handed a menu "
             "and no judgement, which is the one thing only you can give them")]


# -- the proof: per option, what would show its answer was carried out ----------------------


def _proof_entries(proof: dict) -> list[dict]:
    return [e for e in proof.values() if isinstance(e, dict)]


def _proof_problems(spec: dict, where: str) -> list[str]:
    """Why this question's `proof` may not be filed — [] when it may, or when there is none.

    `config_patch_live` reads the patch the decision proposed, so a question carrying none
    would be checked forever negatively; it is refused here, where the run can still fix it.
    """
    proof = spec.get("proof")
    if not proof:          # absent, or the `{}` a constrained decoder pads every field with
        return []
    options = spec.get("options")
    picks = [str(o) for o in options] if isinstance(options, list) else []
    if not picks:
        return [f"{where}: 'proof' is keyed by OPTION — give the question its 'options' first"]
    out = [f"{where}: {p}" for p in proofs.problems(proof, picks)]
    if (not isinstance(spec.get("config_patch"), dict) and isinstance(proof, dict)
            and any(str(e.get("predicate") or "").strip() == _NEEDS_PATCH
                    for e in _proof_entries(proof))):
        out.append(f"{where}: predicate {_NEEDS_PATCH!r} checks that the decision's "
                   "'config_patch' is live — this question carries none")
    return out


def proof_note(proof: dict | None) -> str:
    """The observation's PROOF clause for a filed record, or "" when the ask carried none.

    A predicate the registry does not know is not refused — it is a check only that routine can
    compute — but the run must hear that nobody else will check it.
    """
    if not proof:
        return ""
    named = [str(e.get("predicate") or "").strip() for e in _proof_entries(proof)]
    if unknown := list(dict.fromkeys(p for p in named if p and not proofcheck.known(p))):
        return (f" PROOF: {', '.join(f'`{p}`' for p in unknown)} is not a predicate this "
                f"instance checks (it checks {', '.join(sorted(proofcheck.PREDICATES))}), so "
                "nothing here will ever read it: once that option is chosen the daily sweep "
                "records it SELF-ATTESTED — your own word that the work landed, which is what "
                "the operator will read. Say so where it can be read.")
    return (" PROOF: filed per option; once answered, the daily sweep checks the chosen "
            "option's predicate and the decision stays open until it holds.")
