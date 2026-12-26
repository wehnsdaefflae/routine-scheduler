"""The `vision` util (`util-seed/utils/vision`) against a faked OpenRouter: which model is asked,
what an input becomes, and that a call ends inside the deadline it was given.
"""

from __future__ import annotations

import json
import sys

import httpx
import pytest

from seed_utils import load_seed_util


@pytest.fixture
def vision(monkeypatch):
    monkeypatch.setenv("OPENROUTER_VISION_KEY", "test-key")
    monkeypatch.delenv("RSCHED_UTIL_TIMEOUT_S", raising=False)
    return load_seed_util("vision")


@pytest.fixture
def provider(monkeypatch):
    """The requests made; each is answered with the next queued status, then with 200."""
    class Provider:
        def __init__(self):
            self.statuses, self.asked, self.timeouts = [], [], []
            self.choice = {"message": {"content": " a cat "}}

        def post(self, url, *, json, headers, timeout):
            assert headers == {"Authorization": "Bearer test-key"}
            self.asked.append(json)
            self.timeouts.append(timeout)
            status = self.statuses.pop(0) if self.statuses else 200
            return httpx.Response(status, json={
                "choices": [self.choice],
                "usage": {"prompt_tokens": 7, "completion_tokens": 2}})

    it = Provider()
    monkeypatch.setattr(httpx, "post", it.post)
    return it


def test_the_answer_comes_back_with_its_cost(vision, provider, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vision", "https://x.test/a.png", "--prompt", "what?",
                                      "--json"])
    assert vision.main() == 0
    model = vision.TASKS["describe"][0]
    assert json.loads(capsys.readouterr().out) == {"model": model, "text": "a cat",
                                                   "usage": {"in": 7, "out": 2}}
    (asked,) = provider.asked
    assert (asked["model"], asked["max_tokens"]) == (model, 2048)
    assert asked["messages"][0]["content"] == [
        {"type": "text", "text": "what?"},
        {"type": "image_url", "image_url": {"url": "https://x.test/a.png"}}]


@pytest.mark.parametrize("url", ["https://x.test/docs/paper.pdf", "https://x.test/docs/paper.PDF",
                                 "https://x.test/docs/paper.pdf?dl=1#page=2"])
def test_a_pdf_url_is_sent_as_a_file_to_the_pdf_model(vision, provider, url):
    """As an image part the PDF model was handed a document labelled as a picture."""
    vision.run([url], "summarise", "describe", None, 64)
    (asked,) = provider.asked
    assert asked["model"] == vision.TASKS["pdf"][0]
    part = asked["messages"][0]["content"][1]
    assert part["type"] == "file"
    assert part["file"]["file_data"] == url
    assert part["file"]["filename"].lower() == "paper.pdf"


def test_local_files_are_embedded_by_type(vision, tmp_path):
    for name, kind in (("shot.png", "image_url"), ("doc.pdf", "file")):
        (tmp_path / name).write_bytes(b"data")
        assert vision.part_for(str(tmp_path / name))["type"] == kind
    (tmp_path / "notes.txt").write_bytes(b"hi")
    with pytest.raises(ValueError, match="unsupported type text/plain"):
        vision.part_for(str(tmp_path / "notes.txt"))
    with pytest.raises(ValueError, match="not a file"):
        vision.part_for(str(tmp_path / "absent.png"))


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
def test_an_answer_left_in_the_reasoning_is_returned(vision, provider, capsys, field):
    """A reasoning model cut off at the token cap leaves `content` empty or out."""
    provider.choice = {"message": {field: " a blue square "},
                       "finish_reason": "length"}
    assert vision.run(["https://x.test/a.png"], "p", "ui", None, 64)["text"] == "a blue square"
    assert f"returned its answer in `{field}`" in capsys.readouterr().err


def test_an_answer_with_no_text_is_a_failure_that_says_why(vision, provider, monkeypatch, capsys):
    provider.choice = {"message": {"content": "", "reasoning": " "}, "finish_reason": "length"}
    monkeypatch.setattr(sys, "argv", ["vision", "https://x.test/a.png", "--prompt", "p",
                                      "--json"])
    assert vision.main() == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "NO text while billing 2 completion tokens (finish_reason='length')" in err
    assert "--max-tokens" in err


def test_a_rate_limited_model_is_followed_by_its_fallback(vision, provider):
    provider.statuses = [429]
    assert vision.run(["https://x.test/a.png"], "p", "ocr", None, 64)["text"] == "a cat"
    assert tuple(a["model"] for a in provider.asked) == vision.TASKS["ocr"]


@pytest.mark.parametrize(("status", "task", "override"),
                         [(500, "ocr", None), (429, "pdf", None), (429, "ocr", "my/model")])
def test_nothing_else_is_asked_twice(vision, provider, status, task, override):
    provider.statuses = [status]
    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        vision.run(["https://x.test/a.png"], "p", task, override, 64)
    assert len(provider.asked) == 1


def test_both_requests_end_inside_the_calls_deadline(vision, provider, monkeypatch):
    monkeypatch.setenv("RSCHED_UTIL_TIMEOUT_S", "60")
    provider.statuses = [429, 429]
    with pytest.raises(RuntimeError, match="HTTP 429"):
        vision.run(["https://x.test/a.png"], "p", "ocr", None, 64)
    assert len(provider.timeouts) == 2
    assert all(t <= 50 for t in provider.timeouts)


def test_a_call_made_by_hand_has_each_requests_own_cap(vision):
    assert vision.deadline_s() == 2 * vision.REQUEST_TIMEOUT_S


def test_a_missing_key_is_named(vision, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_VISION_KEY")
    monkeypatch.setattr(sys, "argv", ["vision", "https://x.test/a.png", "--prompt", "p"])
    assert vision.main() == 1
    assert "OPENROUTER_VISION_KEY is not set" in capsys.readouterr().err
