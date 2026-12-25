"""The scheduler's own calls of the reserved `remote` util (rsched/machines/remote.py): bound to
the one machine asked about, with the env a routine bound to it receives, jailed run-less."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rsched.config import MachineConfig
from rsched.machines import bindings, remote


def test_a_call_is_bound_to_the_one_machine_and_jailed_with_the_runless_policy(tmp_path,
                                                                               monkeypatch):
    seen: dict = {}

    def run_util(home, name, args, *, timeout, policy, extra_secrets):
        seen.update(home=home, name=name, args=args, timeout=timeout, policy=policy,
                    env=extra_secrets)
        return 0, "out", "err"

    monkeypatch.setattr("rsched.execution.utils_run.run_util", run_util)
    monkeypatch.setattr("rsched.sandbox.sandbox.base_policy", lambda server: ("policy", server))
    catalog = {name: MachineConfig(name=name, host=f"{name}.lan", user="agent", key_var="K")
               for name in ("gpu", "build")}
    server = SimpleNamespace(libraries_home=tmp_path / "lib", machines=catalog)

    assert remote.call(server, "gpu", ["queue", "gpu", "--json"], timeout=7,
                       secrets={"K": "PEM"}) == (0, "out", "err")
    assert (seen["home"], seen["name"], seen["args"], seen["timeout"]) == (
        tmp_path / "lib", remote.REMOTE_UTIL, ["queue", "gpu", "--json"], 7)
    assert seen["policy"] == ("policy", server)
    assert json.loads(seen["env"][bindings.MACHINE_KEYS_VAR]) == {"gpu": "PEM"}
    assert [m["name"] for m in json.loads(seen["env"][bindings.MACHINES_VAR])] == ["gpu"]
