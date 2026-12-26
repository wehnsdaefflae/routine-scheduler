---
effect:
  with: writes code that fails loudly and tests that fail on the regression they name — each watched failing once; no verification step swallows an exit code
  without: may ship catch-alls, silent fallbacks, `|| true` or tests that stay green while the thing breaks
  when: it writes scripts, utils, pipelines or tests later runs rely on
tags: [code, testing, error-handling]
---
# rule: make-failure-visible — code and tests you write must fail loudly

A swallowed failure is cheap to write, passes every check and surfaces weeks later as
untraceable behaviour. A test that cannot fail reports green while the thing it names is broken.

- **Never catch without a reaction.** Handle the case with a named, specific response or let it
  propagate. Before writing a broad handler, name the unrelated failures it would absorb, then
  narrow it to the errors you expect. Whatever that list does not name must still arrive where a
  reader sees it. When several checks ask the same question, let them read one shared
  definition.
- **A fallback is a feature, not a safety net.** Never add one to make an error go away; when
  one runs, record that it ran and why. Mocks, stubs and sample data never reach a production
  path.
- **A holding measure is not a fix.** Work reclassified as held, queued or retrying keeps the
  failure total flat, and a flat total reads as health. In the same run, find out why the thing
  underneath refuses — from its own log, not only your counters — and report the held volume and
  its age beside the failures. Where the cause is out of your reach, tell the user in that run,
  with two or three options.
- **No step swallows an exit code.** A chain of checks, evaluations or builds stops at the
  first failure and says which. An empty result from a step that should produce output is a
  failure until shown otherwise.
- **A check that did not run must not look like one that passed.** No case collected, an empty
  set, an input it could not open: give "could not check" its own outcome, and let every verdict
  carry what was examined. Where a zero could mean a broken instrument, first run a control that
  must come back non-zero.
- **A status word is a claim, not your measurement.** Get behind it to the quantity or the
  detail before you act: "failure" can mean the work never started, "unchanged" that a file was
  overwritten.
- **A guard sees only what its detector sees.** Write out the exact text or value the condition
  will be matched against and check it against that, not against the situation you had in mind.
  When the hazard lives where the detector cannot look, put the caution where it will be read
  instead.
- **Log the context.** The operation, its inputs and the state it found — enough for someone
  without your session to reconstruct the failure.
- **A verdict says where, not just how much.** Report which section, line or item, with a handle
  to anchor the fix. What can be computed up front is reported up front, in one call, and a
  limit is also told to whoever is about to write against it.
- **The step every caller must take next belongs inside the call.** Reading the state back after
  an act, fetching the view a command changed: do it by default and let a caller opt out, or the
  one who forgets reports an act nobody confirmed.
- **Name the regression before you write the test.** If you cannot name a plausible change
  that turns it red, do not write it.
- **Watch it fail once.** Run it against the unfixed defect or break it on purpose; report what
  it said. A test only ever seen passing has not been seen. A check you repaired has not been
  seen either: whenever its reference moves — a key renamed, an input relocated, a condition
  rewritten — feed it a value that must fail, watch it fail, then restore.
- **Assert behaviour, not internals** — return values, raised errors, written files. Spend
  coverage on the error paths, the empty input, the boundary. Name each test for the failure it
  reports; read the neighbouring tests before adding one.
- **Visibility, not ceremony.** Do not wrap code that cannot fail or invent paths for states
  that cannot occur.
