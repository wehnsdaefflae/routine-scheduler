"""The `ask_user` action's GRAMMAR — one question, or a batch of them (D212).

Its own module because `engine/actions/actions.py` may only shrink. An `ask_user` carries EITHER one
question (`question` + its `options` / `default` / `request` / `config_patch` / `blocks_work` /
`proof` / `supersedes`) OR a `questions` list, each entry carrying those fields for itself —
never both, or the applier would have to pick one silently. A `proof` is checked by
`engine/asks/askproof.py`.

A batch never blocks the process: `mode: "blocking"` parks the run on ONE answer, which means
nothing for several; `blocks_work` marks the questions that stop the work instead.

A card offering a CHOICE must also recommend one (D345, `_unrecommended`): the refusal and the
per-turn `ask_user` contract say the same thing, in the same words, because prose alone was
measured not to move it.
"""

from __future__ import annotations

from . import askproof

#: ask_user's pick-one list, per question — held here, where the refusal can say why.
ASK_OPTIONS_MAX = 5
#: Below this many options there is nothing to recommend BETWEEN: one choice is a confirmation,
#: and a card with none is not a pick-one at all.
ASK_RECOMMEND_FROM = 2
#: What a recommendation READS like — one stem PER LANGUAGE, deliberately not a vocabulary: the
#: per-turn contract says "ALWAYS RECOMMEND one, after them, with its single reason and the
#: runner-up's cost", so the refusal can name the exact line to write, and a run that writes it
#: passes. A wider list ("suggest", "I'd pick") would admit prose that never states a choice —
#: measured over 1,090 live multi-option cards, "recommend" is 179 of the 208 that said anything
#: at all — and would make the refusal unable to say what is missing.
#:
#: A card takes its READER's language, and so does the line carrying the judgement — so the
#: stem is per language, or a card that recommends one is refused for saying so in the language
#: its reader reads. A language earns its stem by the fleet writing cards in it, measured; a
#: near-synonym never does.
_RECOMMEND = ("recommend", "empfehl", "empfohlen")


def _unrecommended(question: str, options: object, where: str) -> list[str]:
    """D345, the operator's words: *"Refuse a card with 2+ options and no recommendation,
    naming the missing line"*.

    The order was already in the per-turn contract and in the ask-policy rule, and prose moved
    what prose can move: across 431 cards before the first-person ban and 106 after,
    first person in an option fell 57%→32% — while the median question GREW 1,172→1,602 chars
    and the share with NO recommendation ROSE 75%→82%. A card is decided at a glance or not
    decided at all, and the one line that makes that possible was the line most often missing.
    """
    picks = options if isinstance(options, list) else []
    asked = question.lower()
    if len(picks) < ASK_RECOMMEND_FROM or any(stem in asked for stem in _RECOMMEND):
        return []
    return [(f"{where}: a card with {len(picks)} options must RECOMMEND one — the line is "
             "missing. Write it after the options, naming the one you recommend, its single "
             "reason and the runner-up's cost. Without it the reader is handed a menu and no "
             "judgement, which is the one thing only you can give them")]
#: Questions one action may ask at once — the schema's `maxItems`, restated where enforced.
ASK_QUESTIONS_MAX = 16
#: The single-question fields a batch moves INTO each question.
_PER_QUESTION = ("options", "default", "request", "config_patch", "blocks_work", "proof",
                 "supersedes")
#: `questions` entries' fields.
_ITEM_FIELDS = frozenset({"question", *_PER_QUESTION})


def _item_problems(spec: object, where: str) -> list[str]:
    """One question of a batch, checked as the whole action would be checked."""
    if not isinstance(spec, dict):
        return [f"{where} must be an object with its own 'question'"]
    problems: list[str] = []
    if not str(spec.get("question") or "").strip():
        problems.append(f"{where} needs a non-empty 'question' — what you are asking, "
                        "self-contained")
    options = spec.get("options")
    if options is not None and (not isinstance(options, list)
                                or not all(isinstance(o, str) and o.strip() for o in options)):
        problems.append(f"{where}: 'options' must be a list of non-empty pick-one choices")
    elif options is not None and len(options) > ASK_OPTIONS_MAX:
        problems.append(f"{where}: at most {ASK_OPTIONS_MAX} 'options' — a longer list "
                        "is a question to rephrase, not a menu")
    problems += _unrecommended(str(spec.get("question") or ""), options, where)
    if (patch := spec.get("config_patch")) is not None and not isinstance(patch, dict):
        problems.append(f"{where}: 'config_patch' is the PATCH body as an object")
    problems += askproof.problems(spec.get("proof"), options, where=where,
                                  has_patch=isinstance(spec.get("config_patch"), dict))
    if unknown := sorted(set(spec) - _ITEM_FIELDS):
        problems.append(f"{where}: unknown field(s) {unknown} — a question carries "
                        f"'question' and {list(_PER_QUESTION)}")
    return problems


def field_problems(obj: dict) -> list[str]:
    """Every problem with this ask_user's shape — the single form, or the batch."""
    batch = obj.get("questions")
    single = str(obj.get("question") or "").strip()
    if batch is None:
        problems = []
        if not single:
            problems.append("kind=ask_user requires a non-empty 'question' field, or "
                            "'questions' (several questions in one action, each with its own)")
        if len(obj.get("options") or []) > ASK_OPTIONS_MAX:
            problems.append(f"kind=ask_user: at most {ASK_OPTIONS_MAX} 'options' — a longer "
                            "list is a question to rephrase, not a menu")
        problems += _unrecommended(single, obj.get("options"), "kind=ask_user")
        return problems + askproof.problems(
            obj.get("proof"), obj.get("options"), where="kind=ask_user",
            has_patch=isinstance(obj.get("config_patch"), dict))
    problems = []
    if single:
        problems.append("kind=ask_user takes 'question' (one question) or 'questions' "
                        "(several in one action), not both — put the single one in the list")
    # Truthiness, not presence: a constrained decoder emits other kinds' fields as empty
    # strings / false / null (see `actions.normalize_action`).
    if riding := [f for f in _PER_QUESTION if obj.get(f)]:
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
