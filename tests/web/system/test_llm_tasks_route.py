"""`/api/llm-tasks`: the snapshot the console's model-call overlay starts from, and catches up with
after its socket reconnects.
"""

from __future__ import annotations

from rsched.daemon.llm_tasks import DaemonSink
from rsched.endpoints import instrument


def test_every_instrumented_call_reports_to_the_running_app(api_client):
    assert isinstance(instrument._sink, DaemonSink)


def test_the_snapshot_holds_open_processes_and_their_tasks(api_client):
    client, _ = api_client
    assert client.get("/api/llm-tasks").json() == {"processes": [], "tasks": []}
    center = client.app.state.llm_tasks
    center.open_process("create:abc", kind="wizard", label="Create routine: Foo")
    center.ingest({"id": "t1", "phase": "started", "endpoint": "anthropic", "model": "opus",
                   "purpose": "Decompose workflow", "process_id": "create:abc"})
    center.ingest({"id": "t2", "phase": "finished", "endpoint": "openai", "model": "gpt",
                   "purpose": "Test endpoint"})
    snapshot = client.get("/api/llm-tasks").json()
    assert [process["id"] for process in snapshot["processes"]] == ["create:abc"]
    tasks = {task["id"]: task for task in snapshot["tasks"]}
    assert (tasks["t1"]["status"], tasks["t1"]["process_id"]) == ("running", "create:abc")
    assert tasks["t2"]["status"] == "done" and "process_id" not in tasks["t2"]
