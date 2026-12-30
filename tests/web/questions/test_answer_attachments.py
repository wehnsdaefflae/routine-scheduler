"""An answer to a decision may carry FILES — a photograph of the thing the question was about —
and they are delivered the way a message's attachments are: stored under the asker's own
`attachments/`, named on the record the run consumes, and shown to the model as sight."""

from __future__ import annotations

import pytest

from decision_builders import pending_question
from rsched.core.paths import read_json


@pytest.fixture
def asker(api_client, make_routine):
    """(client, the routine's dir) of the one routine `apir`."""
    client, _ = api_client
    return client, make_routine(slug="apir")


def _upload(client, qid: str, name: str = "thing.png", body: bytes = b"\x89PNG\r\n\x1a\nxx"):
    return client.post(f"/api/questions/{qid}/attachments",
                       files={"files": (name, body, "image/png")})


def _filed(d, qid: str) -> dict:
    return read_json(d / "inbox" / f"answer-{qid}.json")


def test_an_uploaded_file_lands_in_the_askers_attachments(asker):
    """Where the asking run's own `read_file` and `view_image` resolve it — the one saver every
    message channel uses, so the path means the same thing on every door."""
    client, d = asker
    pending_question(d, "q-1")
    r = _upload(client, "q-1")
    assert r.status_code == 200, r.text
    rels = r.json()["attachments"]
    assert len(rels) == 1
    assert rels[0].startswith("attachments/") and rels[0].endswith("-thing.png")
    assert (d / rels[0]).is_file()


def test_the_answer_record_names_the_files_the_answer_carried(asker):
    """The run reads the record, so the files have to be on it: the console uploads first and
    names the rels in the answer."""
    client, d = asker
    pending_question(d, "q-2")
    rels = _upload(client, "q-2").json()["attachments"]
    r = client.post("/api/questions/q-2/answer", json={"text": "this one", "attachments": rels})
    assert r.status_code == 200, r.text
    assert _filed(d, "q-2")["attachments"] == rels


def test_a_photograph_with_no_words_is_an_answer(asker):
    """A question about a thing is answered by showing the thing. Before this, an answer with
    files and no text was refused as empty."""
    client, d = asker
    pending_question(d, "q-3")
    rels = _upload(client, "q-3").json()["attachments"]
    r = client.post("/api/questions/q-3/answer", json={"text": "", "attachments": rels})
    assert r.status_code == 200, r.text
    assert _filed(d, "q-3")["attachments"] == rels
    assert client.post("/api/questions/q-3/answer", json={"text": ""}).status_code == 400


def test_an_answer_may_only_name_a_file_that_was_uploaded_for_it(asker):
    """Otherwise the answer promises the run a file it will not find — and a path outside
    `attachments/` would make the answer route a second reader of the routine's directory."""
    client, d = asker
    pending_question(d, "q-4")
    for rel in ("routine.yaml", "../secrets.txt", "attachments/never-uploaded.png",
                "artifacts/report.md"):
        r = client.post("/api/questions/q-4/answer", json={"text": "x", "attachments": [rel]})
        assert r.status_code == 400, f"{rel!r} was accepted: {r.text}"
        assert not (d / "inbox" / "answer-q-4.json").exists()


def test_uploading_to_a_question_that_does_not_stand_is_refused(asker):
    """Bytes in the directory of a decision nobody will read are litter nothing removes."""
    client, _d = asker
    assert _upload(client, "q-unknown").status_code == 404
    assert client.post("/api/questions/q-1/attachments").status_code == 400
