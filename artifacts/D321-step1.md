# D321 step 1 — `static/components/answerform.js` renders through A2UI

Worktree `/home/mark/git-repos/routine-scheduler/.audit-wt/D321`, branch `audit/D321` (cut from
main at `b72567f9`). Save point committed and pushed on parent's instruction: `2b38ff73`.

**This is step 1 of five. The campaign is NOT finished.** The other four surfaces
(`closing-asks.js`, `configproposal.js`, `settled-card.js`, `views/conversations.js`) are
untouched by this increment, deliberately — they are later steps.

## The design decision: (a), the form's internal renderer

**(a).** A2UI is now `answerForm`'s internal renderer. The returned contract
`{ node, input, submit, setSettled }` is unchanged and **no host file was modified**, so the six
surfaces that build on it inherit the A2UI answer path without opting in. Option (b) was rejected
for the reason the brief names: a mode the host opts into is the comparison-surface-beside-the-card
shape the operator has moved past, and it would leave six surfaces answering through two code
paths — which is how the one answer shape forks.

**What (a) cost, and the mechanism that paid for it.** `static/a2ui/render.js`'s `api.write` calls
`paint()`, which does `element.textContent = ""` and rebuilds the whole surface. So an A2UI-drawn
`TextField` is a *new element* after every keystroke — and this field's **identity** is the
contract: `views/questions.js` keeps `form.input` in its arrow-key order (`inputs.indexOf`) and
reads `form.input.value` as a decline reason, `formpersist.js` keys the draft on its
`data-persist`, and the phone rule sizes it by `.answer-input`. A Basic-Catalog field therefore
could not be used. The seam: a new **answer-host catalog** (`static/a2ui/widgets-answer.js`) whose
`HostSlot` component returns the *same host-owned node* on every paint — re-appending a live
element moves it rather than rebuilding it, so value, listeners, attributes and caret survive a
repaint the protocol causes. Measured, not argued: see red-first guard 2.

Three further judgements worth recording:

- The lock is **data**, not a loop. One write to `/sending` disables every control that could
  start a second answer; nothing iterates over buttons, so a control added later cannot be the one
  the loop forgot. (This is why `ActionButton` exists: the Basic `Button` carries no `disabled`
  and no help text, and the access-request decisions are unusable without their help sentences.)
- Settling is the protocol's own `deleteSurface`, as `a2ui-decision.js` does it — not a node swap.
- The envelope is composed **in the browser** (`static/components/answer-surface.js`), not by a
  new server route. No second server composer was added. Reason: every host already holds the
  record and appends the form synchronously, in places with no qid to fetch by (a closing ask on a
  finish banner, an inline strip in a transcript, a blocking question in a run's status), and the
  Decisions page draws one form per card — an envelope fetch per card is exactly what
  `a2ui-decision.js`'s header warns against. `web/a2ui_decision.py` and `web/api_a2ui.py` are
  **unchanged**: they serve the surface an *agent* would stream, which is a different transport
  for the same shape.
- The host catalog deliberately does **not** claim `SCHEDULER_CATALOG_ID`. Two reasons: the
  published `a2ui/scheduler-catalog.json` is schema-checked for declared == reachable (three
  agent-facing components), so registering five undeclared names under that id would make the
  renderer accept trees the catalog's own schema rejects; and `HostSlot` must never be vocabulary
  an agent can reach, since it mounts a node the console owns. Its id is
  `https://routine-scheduler.local/a2ui/v1_0/catalogs/answer-host/catalog.json` and nothing serves
  it to a model.

## Files changed, with new line counts

| file | before | after |
|---|---|---|
| `static/components/answerform.js` | 232 | **303** |
| `static/components/answer-surface.js` | new | **189** |
| `static/a2ui/widgets-answer.js` | new | **160** |
| `tests/ui/test_answerform_a2ui.py` | new | **129** |
| `tests/ui/test_a2ui_on_decisions_page.py` | 104 | **110** |
| `tests/test_chat_question_dedup.py` | 47 | **54** |
| `docs/architecture.md` | — | one passage rewritten |

All under the 350-line budget; no split was needed. `answerform.js` grew by 71 lines and did not
approach the ceiling, so no seam was cut in it.

## Every importer of `answerform.js`, and what I concluded

Grepped `grep -rn "answerform" static/ tests/` (via `code-search`), then read each call site for
which of the four returned members it consumes.

| importer | what it reads | conclusion |
|---|---|---|
| `static/views/questions.js` | `form.input` (arrow-key order via `inputs.indexOf`/`inputs.push`, `.value` as the decline reason), `form.submit(false)` (answer & run now), `form.node` | **heaviest consumer; unchanged and green.** The field is the same element across repaints by construction (guard 2) |
| `static/views/run.js` | `questionPanel(box, q)` | unchanged; green in `test_flows::test_run_view_question_form` |
| `static/views/conversations.js` | `questionPanel(questionBox, s.question)` | unchanged; green in `test_flows` conversation tests |
| `static/components/chat.js` | `strip.node`, `form.node`, `f.setSettled(note)` | unchanged. `setSettled` now deletes the surface and empties the node — same observable result |
| `static/components/transcript.js` | `strip.node`, `form.node` (kept in `qforms`) | unchanged; green in `test_flows::test_run_transcript_inline_blocking_approval_strip` |
| `static/components/closing-asks.js` | `const { node } = answerForm(...)` only | unchanged; `test_closing_asks.py` green (8 tests incl. revise) |

No host file was edited. The only non-host consumer that had to change is a **source-text** test
(below), which pinned a DOM branch the conversion replaced with a composition.

## Tests added, and the verbatim verdict lines

Every call ran in the worktree. Each block includes the `rootdir:` line that proves it.

**New module: `tests/ui/test_answerform_a2ui.py`** (3 browser tests that load a real page and
answer through it):
1. `test_the_decisions_card_draws_its_answer_form_as_an_a2ui_surface` — the card's form holds an
   `.a2-surface`, its options are `.a2-node` drawn components, clicking one posts to
   `POST /api/questions/q-af1/answer` with `{"text": "through A2UI"}`.
2. `test_the_renderers_repaint_leaves_the_hosts_own_answer_field_alone` — marks the live textarea
   with an attribute from the page, holds the answer POST open so the `/sending` write repaints
   mid-flight, then asserts the *same* element is still there with the typed text, while the
   option buttons are disabled.
3. `test_a_host_slot_with_no_host_node_says_so_where_the_field_belongs` — a slot that was never
   registered is reported in place with `data-code="MISSING_SLOT"`.

Also re-scoped: the two `test_a2ui_on_decisions_page.py` tests that counted `.a2-surface`
**page-wide** to mean "the fold's surface". The card's own form is now a surface too, so a
page-wide count had become an assertion that the form was *not* converted; both are now scoped to
`.q-a2ui .a2-surface`, which is what each docstring actually claims. And
`test_chat_question_dedup.py::test_answerform_quick_mode_drops_the_free_text_row` pinned the
literal `const row = quick ? null`, which the conversion removed; it now pins the same property
where it lives — `if (!quick) {` / `body.push("answer-row")` in `answer-surface.js`, and
`askBack: askBack && !quick` in `answerform.js`.

### Verdict lines, verbatim

**(1) The regression wall + the A2UI page, BEFORE re-scoping the two stale counts:**
```
rootdir: /home/mark/git-repos/routine-scheduler/.audit-wt/D321
======================== 2 failed, 18 passed in 58.65s =========================
```
Failures were `test_an_open_decision_offers_the_a2ui_rendering_folded_shut` and
`test_closing_the_fold_tears_the_surface_down`, both on page-wide `.a2-surface` counts. Every
answerform regression test passed in this same run: `test_answer_once` (2),
`test_answer_not_resurrected` (3), `test_answer_survives_and_revises` (2), `test_closing_asks` (8).

**(2) The three new tests + the five re-scoped A2UI page tests (`-m ui`):**
```
rootdir: /home/mark/git-repos/routine-scheduler/.audit-wt/D321
============================== 8 passed in 9.82s ===============================
"verdict": "green"
```

**(3) Non-browser pass — the rewritten source test, the catalog schema, the server composer:**
```
rootdir: /home/mark/git-repos/routine-scheduler/.audit-wt/D321
============================== 22 passed in 2.01s ==============================
"verdict": "green"
```

**(4) The other hosts (config bridge, run-now, phone layout, decline, withdrawn, patch band,
unproven) — 37 tests:**
```
rootdir: /home/mark/git-repos/routine-scheduler/.audit-wt/D321
============================= 37 passed in 48.68s ==============================
"verdict": "green"
```
This includes `test_mobile_layout::test_the_answer_placeholder_is_not_clipped_on_a_phone`, which
*measures* the rendered field (`scrollHeight <= clientHeight`), and
`test_decision_decline::test_whatever_is_typed_in_the_answer_box_rides_along_as_the_reason`, which
exercises `form.input.value` through the host.

**(5) `tests/ui/test_flows.py` whole — the run-view panel, both inline strips, the option-wrap
rule, the arrow-key repaint race — 70 tests:**
```
rootdir: /home/mark/git-repos/routine-scheduler/.audit-wt/D321
======================== 70 passed in 128.41s (0:02:08) ========================
```

**(6) `quality` (ruff + mypy), run AFTER both new modules existed and after the test-module
edits:**
```
Verified source: /home/mark/git-repos/routine-scheduler/.audit-wt/D321/src/rsched/__init__.py
All checks passed!
Success: no issues found in 625 source files
```
(exit 0. This covers the parent's `I001` warning: no import-order finding.)

**Two calls that were NOT reds** and are recorded so nobody re-reads them as such:
- one call died on the box-wide lock after I lowered `--lock-wait` to 250 s:
  `"invocation_error": "the gate lock was still held after 250s, so pytest never ran (flock exit 1, empty log)"` — pytest never started;
- one `then_script` call was killed at 300 s (`script 'candidate_gate' timed out after 300s`)
  because a `then_script` carries no `timeout_s` and the box lock was held. Both were re-run as
  ordinary `script` calls with `--lock-wait 1700` / `timeout_s 1800`.

## Red-first evidence

Each guard: the production line neutered, the verbatim red line, and the proven restore (file size
back to the exact pre-neuter byte count).

**Guard 1 — the mount.** Neutered `renderer = mountSurface(node, store, surfaceId, { onEvent });`
→ `renderer = null;  // NEUTERED` in `answerform.js`.
```
tests/ui/test_answerform_a2ui.py:40: AssertionError
E       AssertionError: Locator expected to have count '1'
E       Actual value: 0
============================== 1 failed in 17.26s ==============================
```
The failure dump shows the card rendered with **no answer controls at all**, so the assertion is
not vacuous. Restored: `answerform.js` back to **17702 bytes**, its exact pre-neuter size.

**Guard 2 — the host slot (the mechanism design (a) rests on).** Neutered `HostSlot` to
`const node = document.createElement("textarea");  // NEUTERED` — i.e. made it draw a fresh field
each paint, exactly as a Basic `TextField` would.
```
tests/ui/test_answerform_a2ui.py:70: AssertionError
E       AssertionError: Locator expected to have count '1'
E       Actual value: 0
============================== 1 failed in 17.25s ==============================
```
The dump shows the options and the answer button present but **no field**, so the slot really was
the failing mechanism. Restored: `widgets-answer.js` back to **8523 bytes**.

**Guard 3 — the missing-slot report.** Neutered the `throw new A2uiRenderError(..., "MISSING_SLOT")`
→ `return document.createElement("div");  // NEUTERED`.
```
tests/ui/test_answerform_a2ui.py:129: AssertionError
E       AssertionError: the missing slot was not reported in place: {'drawn': 'the rest of the surface drew', 'code': None, 'registered': True, 'lent': True}
E       assert None == 'MISSING_SLOT'
============================== 1 failed in 2.40s ===============================
```
The three **positive** facts in that same dict passed (`registered: True`, `lent: True`,
`drawn: 'the rest of the surface drew'`), so the `code is None` assertion is not satisfied by a
page that failed to render. Restored: `widgets-answer.js` back to **8523 bytes**, and the whole
set re-run green afterwards (verdict lines 3–6 above were all produced on the restored tree).

## Doc surfaces grepped and changed

Grepped `answer form|answerform|A2UI|a2ui|Basic Catalog alone` across `docs/` and
`static/views/help.js`, plus `widgets-input|widgets-layout|a2ui/` across `docs/` and
`static/index.html`.

- **`docs/architecture.md` — changed.** It claimed *"Registered today: the Basic Catalog alone"*,
  which this change falsifies. The passage now names the answer-host catalog and its five
  components, states that it is the host's own and never served to a model (and why), keeps the
  agent-facing `scheduler-catalog.json` correctly described as declared-but-unregistered, and adds
  a paragraph on the D321 conversion: the browser-side composer, the unchanged returned contract,
  the `HostSlot` reason, and the `/sending` lock.
- **`static/views/help.js` — no change needed:** zero hits for the answer form or A2UI.
- `docs/contracts.md` mentions `answerform.js questionPanel` twice, both in descriptions of
  *which surface* renders a blocking question — still true, nothing stale.
- `static/index.html` links stylesheets, not the a2ui widget modules (they are imported as ES
  modules), so no link needed for the two new files.

## What is NOT done, and what is unverified

- **The four other surfaces are untouched.** `closing-asks.js`, `configproposal.js`,
  `settled-card.js`, `views/conversations.js` — not edited, not read beyond what was needed to
  judge the importers. The campaign has four steps left.
- **No whole-tree scanner pass.** The five tree scanners (linter / type / dead-code /
  size-ratchet / policy test modules) are collected only by an unnarrowed run, which I did not
  make; the parent runs them. In particular I have **not** seen the size ratchet or the policy pin
  collect my new files, though `quality` (ruff + mypy over 625 files) is green and the new test
  module's docstrings are one paragraph each with all-lowercase function names by construction.
- **No version bump, no CHANGELOG entry, no release gate** — by instruction.
- The branch is **not rebased** onto main (two releases landed since `b72567f9`); left as the
  parent directed.
- Nothing was built and left untested: every file in this increment is exercised by a test that
  ran green on this tree.

## The operator decision this step turned out to need (stated, not asked)

The Decisions page now renders each decision through A2UI **twice**: the card's own answer form
(this change, the authorized replumbing) and the `render through A2UI` fold beside it
(`a2ui-decision.js` + `GET /api/questions/{qid}/a2ui`, D310 step 5), which exists only because the
earlier correction said A2UI must sit *beside* the card rather than replace it. That premise is
the one the operator has now overridden. So once the campaign lands, the fold is redundant
operator-facing clutter, and the question is whether it should be removed — leaving
`a2ui-decision.js` / `api_a2ui.py` as the **agent-facing** path only (a routine streaming its own
ask), which is the job they are genuinely still needed for. I did not touch it: removing a surface
the operator asked for is his call, and it is not step 1's scope.

## Judgement on the envelope shape, for the four remaining steps

**The seam generalizes, and the split is the right one — but only three of the four surfaces want
the whole of it.** `answer-surface.js` (compose an envelope from a record) and
`widgets-answer.js` (the host catalog) are deliberately separate: the catalog is reusable
vocabulary, the composer is one surface's shape. For the next steps:

- `closing-asks.js` and `views/conversations.js` host `answerForm`/`questionPanel`, so they already
  inherit the A2UI answer path through this change. What is left for them is their own *chrome*
  (the banner block, the question card) — those should compose their own small envelopes and reuse
  `widgets-answer.js` directly. Do **not** extend `answerSurface()` with their chrome: its
  parameter list is already at the edge of readable, and a composer that serves four surfaces is
  how a shared function becomes a switch.
- `settled-card.js` is pure presentation (a receipt with a revise control). It needs `ConsoleRow` /
  `HintText` / `ActionButton` and no `HostSlot` at all — the cleanest of the four.
- `configproposal.js` is the one to watch: it *posts* (apply/dismiss) and owns an honesty gate that
  verifies every key landed. Its gestures should be agent events routed by the host, as here, and
  the apply call must stay in the host — if an envelope ever carries the POST, the campaign's one
  invariant (one answer writer, one route) is gone.
- One concrete gap the next step will hit: the host catalog has **no conditional visibility**. The
  protocol's ChildList template instantiates one component id per array item, so it expresses
  repetition, not "show this part". Here that was solved by composing the body list from the parts
  the record actually has — fine for a form built once per record, but a surface that must
  show/hide a part *after* mount (a receipt replacing a form in place) will need either a
  `deleteSurface` + recompose (what `setSettled` does now) or a new host component that reads a
  boolean path. `deleteSurface` + recompose is the cheaper and more protocol-honest of the two;
  recommend it before adding vocabulary.
