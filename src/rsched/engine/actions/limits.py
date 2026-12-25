"""The engine's DEFAULT operation limits, served once for the console to measure elapsed action
time against.

Every entry is the constant the handler itself applies, so the served number cannot drift from
the enforced one. Only kinds that run with a deadline are listed: an ABSENT kind means engine
work inside the turn, which has no operation limit, and nothing fills the gap.
"""

from __future__ import annotations

from rsched.engine.children.wait import WAIT_DEFAULT_TIMEOUT_S
from rsched.execution.scripts import SCRIPT_TIMEOUT_S
from rsched.execution.shellrun import SHELL_DEFAULT_TIMEOUT_S
from rsched.execution.utils_run import UTIL_DEFAULT_TIMEOUT_S

#: action kind → the seconds the engine allows it when the action names no `timeout_s`.
LIMITS: dict[str, int] = {
    "util": UTIL_DEFAULT_TIMEOUT_S,          # utilcall.do_util
    "script": SCRIPT_TIMEOUT_S,              # scriptcall.do_script
    "shell": SHELL_DEFAULT_TIMEOUT_S,        # shellcall.do_shell
    "wait": WAIT_DEFAULT_TIMEOUT_S,          # engine/children/wait.wait
}
