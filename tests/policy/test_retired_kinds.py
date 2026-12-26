"""A RETIRED action kind is named nowhere the engine or the console still decides by kind, and a
model that emits one is taught what carries the job now."""

from __future__ import annotations

import ast
import re

import pytest

from rsched.core.actionkinds import KINDS
from rsched.core.schema_guard import validate
from rsched.engine.actions.actionschema import ACTION_SCHEMA
from rsched.engine.actions.retiredkinds import RETIRED, hint
from rsched.engine.actions.validate import KIND_FIELDS
from rsched.engine.models.judge import diagnose
from tree_index import SRC, Parsed, over, static_texts

#: The file whose whole job is the retired spelling.
REGISTER = "engine/actions/retiredkinds.py"

#: Kind names that were RENAMED away and must never key a table or a comparison again. They live
#: here and not in a src register: that would exist to CORRECT a run spelling one, and nothing on
#: disk does.
RENAMED_AWAY = frozenset({"task", "spawn", "subtask", "subruns"})

#: Where naming a retired kind is CORRECT, with the reason — never a silent exemption.
#: A kind that retired into a util capability leaves RECORDS behind, read for as long as
#: transcripts exist: replayed observations, search hits, the run page. No entry may decide what
#: a LIVE action does, so each names the reader, and none has an end date.
RENDERS_RECORDS: dict[str, str] = {
    "engine/observations/floor.py": "OWN_ERRORS: whose renderer words an `error` result — floor 1 runs "
                           "BEFORE the per-kind chain, so a recorded error of a retired kind "
                           "would otherwise be re-worded by the generic wording on a replay",
}

#: The console's counterpart of RENDERS_RECORDS: JS modules that render a RECORDED transcript.
RENDERS_RECORDS_JS: dict[str, str] = {
    "static/components/transcript/turn-box.js": "a turn of any past run",
    "static/components/transcript/obs-text.js": "an observation body in a past run",
    "static/views/conversations/command-result.js": "a slash command's recorded result",
    "static/components/transcript/waiting-label.js": "the in-flight label a replayed turn still carries",
}

#: Floors on the scan's MACHINERY, never on its hits (zero hits is the healthy state): a
#: detector that stops recognising tables must go red, not pass vacuously.
MIN_TABLES = 150
MIN_JS_COMPARISONS = 80

_JS_COMPARE = re.compile(r"""kind\s*[!=]==?\s*["']([a-z_]+)["']""")
_JS_ARRAY = re.compile(r"""\[([^\[\]]*)\]""")
_JS_WORD = re.compile(r"""["']([a-z_]+)["']""")
#: A module-level object literal and its keys: a per-kind table (`KIND_TEXT`, `BRIEF_FIELD`) keys
#: on kinds exactly as a chain of comparisons does.
_JS_TABLE = re.compile(r"^const \w+ = \{(.*?)\};$", re.MULTILINE | re.DOTALL)
_JS_KEY = re.compile(r"(?:^|[,{])\s*([a-z_]+):", re.MULTILINE)
#: How many live kinds a literal's keys must name to be a table OF kinds, not one that merely
#: shares an ordinary word (`report`, `job`) with them.
KIND_TABLE_KEYS = 3


# ── the register ───────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("old", sorted(RENAMED_AWAY))
def test_a_word_renamed_away_is_no_kind_and_gets_no_correction(old):
    """Nothing on disk spells one, so there is no register to correct it: the word is refused by
    the schema, declares no fields, and is NOT answered by the retirement register, whose promise
    ("a util carries it now") would be false for a word that was only renamed."""
    assert old not in KINDS, f"{old!r} is a live kind again — this list is about dead words"
    assert old not in KIND_FIELDS, f"{old!r} still declares action fields"
    assert old not in RETIRED, f"{old!r} was renamed, not retired into a capability"
    assert validate({"say": "s", "kind": old}, ACTION_SCHEMA) != []
    assert hint({"say": "s", "kind": old}) == ""


@pytest.mark.parametrize("kind", sorted(RETIRED))
def test_a_kind_retired_into_a_capability_is_not_a_kind_and_has_no_fields(kind):
    """The replacement is a CAPABILITY, so there is no kind to fall back on."""
    assert kind not in KINDS, f"{kind!r} is still live — it is not retired"
    assert kind not in KIND_FIELDS, f"{kind!r} still declares action fields"
    assert kind not in RENAMED_AWAY, f"{kind!r} was renamed, not retired — keep them disjoint"
    capability, why = RETIRED[kind]
    assert len(capability.strip()) >= 12 and why.strip()


@pytest.mark.parametrize("kind", sorted(RETIRED))
def test_the_correction_never_promises_a_resend_that_cannot_work(kind):
    """A correction saying "send the SAME action
    again with kind=X" is true only when X is a kind. Promising it for a capability would cost
    a run a turn per attempt forever — there is no action to resend.
    """
    said = hint({"say": "s", "kind": kind})
    assert "RETIRED" in said and "util" in said
    assert "send the SAME action again" not in said
    assert f"kind={kind!r}" not in said
    assert said in diagnose({"say": "s", "kind": kind})   # it reaches the model on the retry


@pytest.mark.parametrize("kind", sorted(RETIRED))
def test_a_retired_kind_is_refused_by_the_schema_itself(kind):
    """The hint teaches; the schema is what makes it unemittable."""
    assert validate({"say": "s", "kind": kind, "prompt": "x"}, ACTION_SCHEMA) != []


def test_an_ordinary_action_gets_no_hint():
    assert hint({"kind": "child", "prompt": "x"}) == ""
    assert hint({"kind": "children"}) == ""


# ── the sweep ──────────────────────────────────────────────────────────────────────────────

def _strings(node: ast.AST) -> set[str]:
    """The string members of a literal table: a set/tuple/list, a frozenset() of one, or a
    dict's keys (`KIND_FIELDS`-shaped tables are keyed by kind)."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in {"frozenset", "set", "tuple"} and node.args):
        node = node.args[0]
    if isinstance(node, ast.Dict):
        elts: list = [k for k in node.keys if k is not None]
    elif isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        elts = node.elts
    else:
        return set()
    return {e.value for e in elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}


DEAD = RENAMED_AWAY | set(RETIRED)
LIVE = set(KINDS)


def _python_kinds(nodes) -> tuple[int, list[tuple[int, str]]]:
    """(how many literal tables name a live kind, where a dead one keys a table or is compared)."""
    tables, dead = 0, []
    for node in nodes:
        words = _strings(node)
        if words & LIVE:
            tables += 1
            dead += [(node.lineno, f"table names {w!r}") for w in sorted(words & DEAD)]
        if isinstance(node, ast.Compare):
            dead += [(node.lineno, f"compares against {c.value!r}") for c in node.comparators
                     if isinstance(c, ast.Constant) and c.value in DEAD]
    return tables, dead


def _js_kinds(text: str) -> tuple[int, list[str]]:
    """The console's half: comparisons, arrays and per-kind tables."""
    compared = [m.group(1) for m in _JS_COMPARE.finditer(text)]
    dead = [f"compares against {word!r}" for word in compared if word in DEAD]
    for m in _JS_ARRAY.finditer(text):
        words = set(_JS_WORD.findall(m.group(1)))
        if words & LIVE and words & DEAD:
            dead.append(f"[{m.group(1)[:60]}]")
    keyed = 0
    for m in _JS_TABLE.finditer(text):
        keys = set(_JS_KEY.findall(m.group(1)))
        if len(keys & LIVE) >= KIND_TABLE_KEYS:
            keyed += len(keys & LIVE)
            dead += [f"a kind table keyed by {w!r}" for w in sorted(keys & DEAD)]
    return len(compared) + keyed, dead


@over(SRC)
def _kind_words(file: Parsed) -> tuple[int, list[tuple[int, str]]]:
    return _python_kinds(file.nodes)


def test_no_python_table_or_comparison_names_a_retired_kind():
    found = {path.relative_to(SRC).as_posix(): hits for path, hits in _kind_words().items()}
    # every file is COUNTED, record-renderers too: only their HITS are allowed
    tables = sum(n for rel, (n, _) in found.items() if rel != REGISTER)
    assert tables >= MIN_TABLES, f"the scan found only {tables} kind tables — widen it"
    bad = [f"{rel}:{line} {what}" for rel, (_, hits) in found.items()
           if rel != REGISTER and rel not in RENDERS_RECORDS for line, what in hits]
    assert bad == [], "retired kinds still decide something:\n" + "\n".join(bad)


def test_no_console_module_names_a_retired_kind():
    found = {f"static/{rel}": _js_kinds(text) for rel, text in static_texts(".js").items()}
    comparisons = sum(n for n, _ in found.values())
    assert comparisons >= MIN_JS_COMPARISONS, f"only {comparisons} kind comparisons — widen it"
    bad = [f"{rel}: {what}" for rel, (_, hits) in found.items()
           if rel not in RENDERS_RECORDS_JS for what in hits]
    assert bad == [], "the console still keys on retired kinds:\n" + "\n".join(bad)


def test_the_record_renderers_exist_and_still_name_a_retired_kind():
    """An exemption whose file moved, or no longer needs it, would hide the next real hit there."""
    python = {path.relative_to(SRC).as_posix(): hits for path, (_, hits) in _kind_words().items()}
    console = {f"static/{rel}": _js_kinds(text)[1] for rel, text in static_texts(".js").items()}
    idle = [rel for rel in RENDERS_RECORDS if not python.get(rel)]
    idle += [rel for rel in RENDERS_RECORDS_JS if not console.get(rel)]
    assert idle == []


def test_the_sweep_sees_a_dead_word_in_each_shape_it_reads():
    source = "A = {'child', 'spawn'}\nB = {'read_file': 1, 'llm': 2}\nif kind == 'task': pass\n"
    assert [line for line, _ in _python_kinds(tuple(ast.walk(ast.parse(source))))[1]] == [1, 2, 3]
    js = ('if (a.kind === "spawn") {}\nconst both = ["child", "llm"];\n'
          "const TEXT = {read_file: 1, script: 2, child: 3, decide: 4};\n")
    assert len(_js_kinds(js)[1]) == 3
