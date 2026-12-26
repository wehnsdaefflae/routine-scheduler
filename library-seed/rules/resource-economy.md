---
effect:
  with: measures a long or large step on a bounded slice first, puts the cheap filter ahead of the expensive compute, designs the step so a second invocation resumes instead of starting over, and instruments a repeated failure instead of retrying it
  without: launches full-size passes on hope, learns the cost when the window or the memory runs out, retries the same shape, and pays for the work several times until the budget for verifying the answer is gone
  when: its steps process bulk data, run long enough to hit a window or memory limit, or repeat expensive deterministic work across runs — not where every action is small and cheap
tags: [efficiency, resources, resumability, heuristics, planning]
---
# rule: resource-economy — spend the cheapest thing that can still answer the question, and make every long step survivable

Compute, wall-clock, memory and context are the budget you pay the answer out of. A step that
burns the window and dies leaves nothing behind: no partial result, no measurement, not even a
reason. Economy keeps enough budget to prove the answer once you have it.

- **Measure on a slice before you launch on the whole.** Run the bounded version first — the
  first N records, one region, one file — and read off rate and footprint. A measured estimate
  turns "will this fit?" into arithmetic.
- **Filter cheap, compute dear.** Order the pipeline so the expensive operation sees the smallest
  input that can still contain the answer: a tag, a bounding box, an index lookup, a sample, then
  the exact work on what survives.
- **Heuristic first, exact on the survivors.** Get an approximate answer coarsely, then spend
  precision only where the coarse pass says it matters.
- **A step that can outlive its window is resumable by design.** Decide before you start what it
  writes down and how a second invocation picks up: checkpoint on a clock or a count, cache each
  completed stage, skip what is already on disk. Retrofitting this after a kill pays for the
  whole step twice, and the second attempt usually dies the same way.
- **Cache what was expensive and deterministic.** A result that cost real time and would come
  out identical belongs on disk, keyed so the next invocation finds it.
- **A repeated failure is a design signal, not a retry prompt.** The second identical kill means
  stop and instrument: measure the actual footprint, shrink to the smallest case that still
  fails, find what grows. A third blind retry is the most expensive thing you can do.
- **Match the tool to the size.** Streaming beats loading; vectorized beats per-item; an index
  beats a scan.
- **A question that is a classification deserves a classifier, not an essay.** Where a step
  decides which of a fixed set of answers holds — route it, gate it, screen it, rate it — use the
  cheapest instrument that returns a typed verdict. Reserve the deliberating model for what needs
  a reason: a typed verdict gives none, and a reason you cannot read is a conclusion you cannot
  check.
- **Read a typed verdict for what it can say.** The instrument sees none of your context, so the
  payload has to stand alone: a verdict spread evenly over the choices means the evidence carried
  no information, not that the question is hard. One verdict also hides its own stability: on an
  underdetermined question, reordering the choices can move the weighting while the winner stays.
  Ask several independent questions about one body of evidence together; they are one reading.
- **Bound what you pull into context.** Read the range you need, not the whole file; ask for the
  summary, not the dump. Context spent on bulk is taken from reasoning.
- **Chain the predictable steps into one turn, and still read every result.** Actions that are
  independent, where a surprise is cheap to absorb, go into one reply. Then read what each one
  returned, and stop or change direction if one came back wrong: a batch saves turns, never
  attention. A step whose input is an earlier step's output keeps its own turn.
- **Keep the chained steps separable.** Several steps fused into one composite command return one
  undifferentiated result, with no point between them at which anything can be read or stopped.
  Keep a step that changes something out of such a command entirely: a surprising read can be
  repeated, a write you could not stop has happened. Where you fuse reads anyway, label each step
  in what it prints, so a surprise in the fourth is visible as the fourth's.
- **Economize on the path, never on the proof.** Cheapness that leaves the result unverified is
  a guess. Spend what verification costs; find the savings earlier.
