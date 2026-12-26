# Test traps in this repo

## The policy tests turn a gate red late

`tests/policy/` holds rules about how code, tests and prose are written, and it fails a release gate
long after your own selection passed. One example: the docstring of a test, or of a test module, is
a single paragraph. Run `tests/policy` over your change before you commit; it takes seconds, a
second gate takes many minutes.

## A test that goes red without the fix can still be wrong

If the test asserts what the bug produces, removing the fix still flips it, so the proof passes
while the defect stands. Assert the state that follows, not only the immediate result:

- For any change to a state machine, drive a second event through the changed path and assert the
  accumulated state. A counter that the first event wrongly resets looks right until the second.
- Check every flag you write. If nothing reads it, the wiring is missing.
