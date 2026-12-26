"""Fakes for the escalation ladder's trigger: a run context, its sub-run registry and a loop
just deep enough for `engine/oversight` to fire a rung against."""

from __future__ import annotations

from pathlib import Path

from rsched.engine.oversight import ladder


class _Transcript:
    def __init__(self, path: Path):
        self.path = path
        self.events: list[tuple[str, dict]] = []

    def event(self, kind, payload, **_kw):
        self.events.append((kind, dict(payload)))

    def kinds(self):
        return [k for k, _ in self.events]


class _Routine:
    """RoutineConfig's slice — no instruction/done_when/finish_line."""

    def __init__(self, tmp_path, **attrs):
        self.dir = tmp_path
        self.slug = "worker"
        self.name = "Worker"
        for key, value in attrs.items():
            setattr(self, key, value)


class _Budgets:
    max_child_depth = 2


class _Server:
    """Enough of ServerConfig for the ladder: where the workflow library lives. A library
    holding the supervisor pattern is the ordinary case; `library=False` is the hard-skip one.
    """

    def __init__(self, tmp_path, *, library=True):
        self.libraries_home = tmp_path / "library"
        if library:
            (self.libraries_home / "workflows").mkdir(parents=True, exist_ok=True)
            (self.libraries_home / "workflows"
             / f"{ladder.SUPERVISOR_WORKFLOW}.py").write_text("META = {}\n", encoding="utf-8")


class LadderCtx:
    """The slice of RunContext the ladder reads; `routine_attrs` land on its routine."""

    def __init__(self, tmp_path, *, turn=20, depth=0, library=True, **routine_attrs):
        self.transcript = _Transcript(tmp_path / "transcript.jsonl")
        self.transcript.path.write_text("", encoding="utf-8")
        self.routine = _Routine(tmp_path, **routine_attrs)
        self.server = _Server(tmp_path, library=library)
        self.budgets = _Budgets()
        self.turn = turn
        self.depth = depth
        self.goals = []          # these five are RunContext fields the ladder reads
        self.last_rung_turn = 0
        self.escalation_requested = False
        self.outcome_claimed_met = False
        self.next_rung_in = 0

    def meter(self):
        return {"turns": self.turn, "max_turns": 100}


class LadderSubs:
    """The subrun manager's one entry point the ladder uses, scripted."""

    def __init__(self, result):
        self.result = result
        self.calls: list[dict] = []

    def start_child(self, action, *, mode, prefix, overrides=None):
        self.calls.append({"action": action, "mode": mode, "prefix": prefix,
                           "overrides": overrides})
        return self.result


class LadderSub:
    """One child run that has already ended."""

    def __init__(self, *, status="ok", summary=""):
        self.status = status
        self.summary = summary
        self.n = 1

        class _Done:
            @staticmethod
            def wait(timeout=None):      # noqa: ARG004 — threading.Event.wait's signature
                return True

        self.done = _Done()


class LadderLoop:
    """The slice of EngineLoop the ladder touches."""

    def __init__(self, ctx, subs, says=(), instruction=""):
        self.ctx = ctx
        self.children = subs
        self.turn_records = [{"say": s} for s in says]
        self.instruction = instruction   # where a child's/conversation's goal text lives
        self.applied_signals: dict[str, str] = {}   # control.json signals already honoured


def ladder_directive(**over):
    """A supervisor's directive as its child returns it, `over` replacing fields."""
    d = {"verdict": "drifting", "disposition": "redirect",
         "instruction": ["Go back to the queue's first item."],
         "next_look": "whether the queue item was built", "next_rung_in": 10}
    d.update(over)
    return d


# The names these builders had; an importer still using one moves to the name on the right.
_Ctx = LadderCtx
_Subs = LadderSubs
_Sub = LadderSub
_Loop = LadderLoop
_directive = ladder_directive
