"""What `view_image` and the auto-attach read of a run: an endpoint that says whether its model
sees images, a context over a tmp dir, and one whose library holds a `vision` util."""

from __future__ import annotations

import json
from types import SimpleNamespace

from rsched.endpoints.media_types import supports_media_type
from rsched.sandbox.machine.place import Place
from util_call_ctx import call_server


class MediaEndpoint:
    """One endpoint serves many models, so the model's own `multimodal` flag is what
    `supports_media` is asked about."""

    def __init__(self, multimodal: bool):
        self.multimodal = multimodal

    def supports_media(self, mime, *, multimodal, audio=False, video=False):
        return supports_media_type(mime, multimodal=multimodal, pdf=True, audio=audio, video=video)


def media_ctx(tmp_path, endpoint=None):
    """A context whose main model answers through `endpoint`; None is a run with no registry."""
    routine = SimpleNamespace(dir=tmp_path, fs_read_roots=[], fs_write_roots=[], models={},
                              efforts={})
    registry = None
    if endpoint is not None:
        ref = SimpleNamespace(multimodal=endpoint.multimodal, context_tokens=200_000)
        registry = SimpleNamespace(for_model=lambda _role, _models, _efforts: (endpoint, ref))
    return SimpleNamespace(routine=routine, grants=None, depth=0,
                           root_run_dir=tmp_path / "runs" / "x",
                           read_roots=lambda: list(routine.fs_read_roots),
                           write_roots=lambda: list(routine.fs_write_roots),
                           server=SimpleNamespace(libraries_home=tmp_path / "utils",
                                                  routines_home=tmp_path / "routines"),
                           registry=registry, seen_paths=set())


def vision_ctx(tmp_path, monkeypatch, *, grants=None):
    """A context a util call's environment can be assembled from, over a library whose `vision`
    util requires VISION_KEY, with the secret stores in `tmp_path`."""
    from rsched.secrets import store as secrets

    monkeypatch.setattr(secrets, "secrets_path", lambda: tmp_path / "store" / "secrets.env")
    home = tmp_path / "lib"
    (home / "utils" / "vision").mkdir(parents=True)
    (home / "utils" / "vision" / "main.py").write_text(
        '"""vision — describe a file.\n\nusage: vision <file>\n'
        'secrets: VISION_KEY\nnet: outbound\nfs: roots\n"""\n', encoding="utf-8")
    routine = SimpleNamespace(slug="seer", dir=tmp_path, fs_read_roots=[], fs_write_roots=[],
                              connections={}, machines=[], grants=dict(grants or {}))
    return SimpleNamespace(server=call_server(home), routine=routine, read_roots=list,
                           write_roots=list, grants=None, depth=0, granted_now=set(), denied_now=set(),
                           grant_args={}, aborted=lambda: False,
                           place=Place("routines", "seer", whole=False))


def described(text: str) -> tuple[int, str, str]:
    """What a `vision` util call that worked returns: exit, stdout, stderr."""
    return 0, json.dumps({"text": text}), ""
