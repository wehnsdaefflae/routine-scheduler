"""Where captured output is cut at its cap, a credential crossing the cut is redacted whole: a head
left on the kept side is one the reader could complete."""

from __future__ import annotations

import io
import json
import string

import pytest

from rsched.redaction.captured_output import read_capped

#: Longer than the envelope a cut capture is wrapped in, so a head left at the cut would show:
#: behind a short value the envelope alone pushes it out of the preview and proves nothing.
VALUE = string.ascii_letters * 4


@pytest.mark.parametrize("before", [0, 20, 60, 80])
def test_a_value_crossing_the_cut_is_redacted_whole(before):
    text = "." * before + VALUE + "-" * 500
    result = read_capped(io.StringIO(text), 200, secrets={"SIGNING_KEY": VALUE})
    assert result.capture_truncated
    preview = json.loads(result)["preview"]
    assert VALUE[:4] not in preview
    assert preview.startswith("." * before + "[sec")
