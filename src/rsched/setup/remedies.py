"""The setup surface said in WORDS — a row's `fix` turned into the sentence that settles it, for
the two readers with no panel to click: `rsched validate` on a terminal and the boot note in
front of a run. The console maps the same kinds to panels.

Nothing is joined or decided here: a wording change alters what an operator is TOLD, never what
is true. Terseness is a hard constraint — `surface_lines` is PROMPT TEXT a run pays for on every
turn, so a remedy is one clause naming the action and its subject; the row's `why` and `effect`
already said why it matters.
"""

from __future__ import annotations

from collections import defaultdict

from .nodes import BLOCKS, INTERRUPTS, NOTE, OK

#: Every `fix` kind and how it READS with no screen to click. This is the whole vocabulary in
#: one place: a kind absent from here renders no remedy, so adding a node type and adding its
#: words is one edit.
#:
#: A `kind:variant` entry is a SECOND wording of one kind, for a fix whose payload changes what
#: can honestly be said. `:any` is the need "one of this class" (`"*"`), which no sentence can
#: name. A `:doc` variant is the case where the obvious act is SELF-UNDOING — a save raises the
#: mapping to cover every held doc, so a util one of them requires comes straight back; the
#: only remedy left is to stop holding the doc.
REMEDIES: dict[str, str] = {
    "switch_on": "switch on {missing} in this routine's capabilities",
    "cover_or_drop": "hold a conduct doc that requires it, or drop it from this routine's "
                     "capabilities",
    # no kind clears a recorded refusal: that is a settled decision, and its row carries no fix
    "grant": "record an exposure decision in this routine's grants",
    "add_secret": "add {name} to the secrets store",
    "add_root": "grant a {mode} root covering {path}",
    "add_root:any": "grant this routine a {mode} root",
    "bind_machine": "bind the machine {name} to this routine",
    "bind_machine:any": "bind a machine to this routine",
    "bind_connection": "bind an account for {provider}",
    "bind_connection:any": "bind an account for the connection it presumes",
    "install_util": "drop {name} from this routine's capabilities; only a run writes a util",
    "install_util:doc": "stop holding {doc}, which requires it and puts any drop straight back; "
                        "only a run writes a util",
    "set_schedule": "give it a cron of its own, or put it in a scheduled lane",
    "lane_schedule": "clear this routine's cron so the file says what happens, or reschedule "
                     "the lane {name}",
    "fix_phase": "have the recipe record the phase under `{expected}`",
    "declare_outcome": "give it {missing} — what it exists to produce for its principal, as "
                       "numbers its runs answer for",
    "revise_recipe": "revise its recipe so its runs stop spending {share} of their actions on "
                     "its own process — drop the stages, records and Done-when lines the task "
                     "does not need",
    "edit_gate": "narrow or drop the gate check {check} — it has never let a fire skip",
    "use_api": "have scripts/{name}.py declare `{expected}` in its docstring header and import "
               "only `rsched.api`",
}

#: Which param decides between a kind's named and `:any` wording.
_ANY_PARAM = {"add_root": "path", "bind_machine": "name", "bind_connection": "provider"}

#: Every `fix` param a template may name — the second half of the vocabulary, and what `_remedy`
#: fills the placeholders FROM. tests/setup/test_remedies.py holds it equal to the `{…}` of every
#: template, so neither half grows past the other. A list param joins with commas (`missing`);
#: everything else is said as it stands.
_PARAMS = ("missing", "name", "mode", "path", "provider", "expected", "doc", "share", "check")


def _params(fix: dict) -> defaultdict[str, str]:
    """One fix's params as the mapping a template formats against — DEFAULTING, never raising:
    a half-filled fix and a template naming a param outside `_PARAMS` both yield a thinner
    sentence. A remedy is rendered inside a diagnostic in front of a run, where an exception
    from a misspelt placeholder would end the run it was meant to inform.
    """
    out: defaultdict[str, str] = defaultdict(str)
    for param in _PARAMS:
        value = fix.get(param)
        out[param] = (", ".join(str(v) for v in value) if isinstance(value, list)
                      else str(value or ""))
    return out


def _wording(fix: dict) -> str:
    """Which REMEDIES entry this payload selects: the kind, its `:any` variant when the param
    that would name the subject is `"*"` or absent, and its `:doc` variant — where it has one —
    when the payload names a covering doc.
    """
    kind = str(fix.get("kind") or "")
    vague = _ANY_PARAM.get(kind)
    if vague and str(fix.get(vague) or "*") == "*":
        kind += ":any"
    if fix.get("doc") and f"{kind}:doc" in REMEDIES:
        return f"{kind}:doc"
    return kind


def _remedy(fix: dict) -> str:
    """One fix in WORDS, or `""` for a kind the table does not hold — a row with no remedy to
    offer ends at its effect.
    """
    template = REMEDIES.get(_wording(fix))
    return template.format_map(_params(fix)) if template else ""


def surface_lines(surface: dict, severities: tuple[str, ...] | None = None) -> list[str]:
    """The surface as flat text — what `rsched validate` prints and what the engine files as a
    boot note. One line per row that is not OK, each ending in the remedy its `fix` names; a
    ready routine yields nothing. `severities` narrows it (the engine passes
    `surface.BOOT_SEVERITIES`); the default shows every such row.
    """
    label = {BLOCKS: "FAIL ", INTERRUPTS: "WARN ", NOTE: "NOTE "}
    out = []
    for n in surface["nodes"]:
        if n["severity"] == OK or (severities and n["severity"] not in severities):
            continue
        tail = f" — {n['effect']}" if n["effect"] else ""
        remedy = _remedy(n.get("fix") or {})
        out.append(f"{label[n['severity']]} {n['id']}: {n['why']}{tail}"
                   + (f" — fix: {remedy}" if remedy else ""))
    return out
