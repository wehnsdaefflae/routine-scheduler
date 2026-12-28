"""Testing the gate of a routine that works in the virtual machine: its predicate would run there,
so while the machine cannot be used the test says so and starts nothing on the host."""

from __future__ import annotations

import yaml

from rsched.scheduling.gates import admission
from servers import authed_client, seeded_server


def test_a_gate_whose_routine_cannot_have_the_machine_is_not_tried(tmp_path, monkeypatch, make_routine):
    server, slug = seeded_server(tmp_path), "gated"
    make_routine(slug=slug)
    path = server.routines_home / slug / "routine.yaml"
    path.write_text(yaml.safe_dump({**yaml.safe_load(path.read_text()), "isolation": "vm"}))

    async def tried(*_a, **_k):
        raise AssertionError("the gate was asked")

    monkeypatch.setattr(admission, "decide", tried)
    with authed_client(server) as client:
        answer = client.post(f"/api/routines/{slug}/gate/test",
                             json={"run_gate": {"checks": [{"kind": "script"}]}})
    assert answer.status_code == 200, answer.text
    said = answer.json()
    assert (said["decision"], said["checks"]) == ("error", [])
    assert "`isolation: vm`" in said["reason"]
