"""`/api/debug/threads`: what a slow console is diagnosed from while it is slow."""

from __future__ import annotations


def test_every_thread_is_named_with_its_stack(api_client):
    client, _ = api_client
    body = client.get("/api/debug/threads").json()
    assert body["in_flight"] == 1                         # this very request
    assert body["threadpool"]["total_tokens"] >= 1
    assert body["threadpool"]["borrowed_tokens"] >= 0
    assert "MainThread" in {thread["name"] for thread in body["threads"]}
    for thread in body["threads"]:                       # "file:line function", innermost last
        assert thread["frames"] and all(":" in frame for frame in thread["frames"])
