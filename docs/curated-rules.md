# The curated rules — provenance and evidence

The **shipped rules** are the ones in the provenance table below: this file's table IS the list
([rules & permissions](rules-permissions.md) says how a routine holds them). Some were distilled
from external prompt-engineering guidance, the rest from this instance's own record. This file
records where each came from, how strong the evidence actually is — and, just as importantly,
**what was evaluated and rejected**, so the set grows on evidence instead of accumulating
folklore.

## The shape decision

The obvious design was an always-on prompt extension: one curated block appended to every
composed prompt, toggleable per routine. It was rejected in favour of ordinary **rules**, for
three reasons that all point the same way:

- **The prompt's scarce resource is attention, not tokens.** The composed prompt is ~21.5k chars
  and cached, so the marginal token cost of more prose is ~0.1x. The real cost is dilution:
  every added instruction competes with the harness contract for adherence. Anthropic's own
  guidance for recent models warns that prompts written for older ones "are often too
  prescriptive… and can degrade output quality"; Aider's field heuristic is that conventions get
  forgotten past ~150–200 lines; Cursor's community warning is that "every always-on rule eats
  tokens from every interaction, whether relevant or not."
- **Relevance is per-routine, not global.** `audit-coverage` earns its place in an audit routine
  and is noise in a scraper. A single global block has to be written for the intersection of all
  routines, which is where generic prompt boilerplate comes from.
- **Traits already are this mechanism**, and a better version of it: selected per routine,
  *adapted* to the task by the generator at creation, then owned and refined by the routine.
  A rule that is not held contributes nothing at all — no truncation, no partial application.

So: no new mechanism, no always-on block, no automatic application. A rule binds when the
routine has it, off when it doesn't.

## Per-rule provenance

The eighteen rules, each with where its content came from. Nine were distilled from external
guidance and carry that evidence; the rest were written from this instance's own record — the
corrections the operator gave, the reports runs filed — and say which part of that record.
Where a rule absorbed earlier ones, the earlier slugs are named so their history stays findable.

| rule | source | evidence strength |
|---|---|---|
| `evidence-discipline` | Anthropic "ground progress claims" (+ the "nothing new" clause of the retired `unexamined-is-not-clean`, a recorded result dated from `reference-decay`, the gap-never-invented-value clause of `fix-the-cause`) | **Strongest in the survey.** Anthropic reports this wording "nearly eliminated fabricated status reports" in their own testing on tasks designed to elicit them. The binary verified/unverified framing (rather than a confidence score) comes from Xiong et al., [ICLR 2024](https://arxiv.org/abs/2306.13063): verbalized confidence is markedly overconfident (ECE > 0.377). The vantage bullet is local evidence (F528, 2026-09-22): two console defects shipped behind a server-side 200 — an iframe the browser refused as mixed content and a relay the page could not authenticate — because the check was made from the daemon, not from the page. |
| `verify-independently` (was `independent-verification`) | Anthropic verifier-subagent guidance + two papers | **Strong and convergent.** Huang et al., [*LLMs Cannot Self-Correct Reasoning Yet*](https://arxiv.org/abs/2310.01798) (ICLR 2024): with no external feedback GPT-3.5 fixed 7.6% of wrong answers while **breaking 8.8% of correct ones** — net negative. [Chain-of-Verification](https://arxiv.org/abs/2309.11495) (ACL Findings 2024) works only in its *factored* form, where verification doesn't attend to the original draft. Anthropic independently: fresh-context verifier subagents outperform self-critique. All three say the same thing, which is why this rule routes to a sequential `child` rather than asking for self-review. |
| `fix-the-cause` (absorbs `error-recovery`, `intent-inference`, `root-cause-fix`) | [Reflexion](https://arxiv.org/abs/2303.11366) for the failure half; this instance's corrections for the rest | The failure half: **Real but heavily caveated.** 91% vs 80% pass@1 on HumanEval — but it depends on ground-truth tests, is capability-gated, *hurts* on MBPP (80.1% → 77.1%), and suffers "degeneration of thought" where flawed reasoning repeats. The rule therefore fires only on a **real external error signal** (nonzero exit, missing path, denied call), never as free-floating reflection. It fires on the SECOND failure of the same step (`repeated-failure`), because the first-failure line of the old rule was noise. The correction half is local: 91 requests to persist a lesson across 27 routines, with same-day repeats — so the rule installs the fix where the next run reads it, in the same run. |
| `work-order` (absorbs `decision-commitment`, `risk-first`) | Anthropic "commit to an approach" + [bitkentech/shipsmooth](https://github.com/bitkentech/shipsmooth)'s risk-quality strategy (Apache 2.0) | The commit half: Anecdotal, but the cheapest block in the set and the failure it targets is billed directly against `max_turns`. The order half: **Design intent only, no effectiveness data**; the source is a small single-author project — so it is carried on the argument, not on the author. The argument is the part that holds: the probability the APPROACH is wrong peaks before anything runs and collapses once a thin path works end to end, while quality only starts to matter once the approach will survive — so work spent on polish before that point is paid for twice. It counters a tendency rather than restating knowledge (models harden as they go and take a plan's reading order for its risk order), which is the bar this file sets. Checked for collision with the three rules nearest it: `work-order` says when to stop deciding, this says which work to take first; `change-scope` says build the smallest thing, this says build the least certain thing first; `make-failure-visible` is unaffected, because the hardening half is explicitly non-optional and expires the licence to skip it. The last two bullets exist to stop the rule being read as permission to ship scaffolding — the failure mode a de-risking rule has if it is written carelessly. |
| `change-scope` (absorbs `change-restraint`, `ponytail`, `reference-decay`) | Anthropic anti-over-engineering + [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) revision `356918eba965ee1eac64bd3a7f0dd02108350de5` (MIT) for the decision order | Anecdotal; named model tendencies. Overlaps this project's own no-backwards-compatibility rule, which is why the shim clause is worded strongly. Ponytail contributes the order in which to reach for an implementation (standard library, platform, installed dependency, then new code), adapted without its hooks or output-style overrides. The deletion-completeness clause is local: prose naming things a change deleted was the commonest drift the audits found. |
| `audit-coverage` (absorbs `review-recall`, `unexamined-is-not-clean`) | Anthropic Opus 4.8 "coverage not filtering" | Anthropic reports measurable recall/precision shifts in internal evals. Relevant here because literal-minded models can read a "don't nitpick" instruction as licence to suppress real findings. The denominator clause — say what was examined and what was skipped — is local: a narrowed scan reported as "all clear" read exactly like a clean one. |
| `make-failure-visible` (absorbs `test-design`, `failure-visibility`) | [`pr-review-toolkit`](https://github.com/anthropics/claude-code/tree/main/plugins/pr-review-toolkit)'s `pr-test-analyzer` and `silent-failure-hunter` | No effectiveness data, but it closes a hole **underneath** `verify-independently`: that rule says "prefer a mechanical check"; a test that asserts the implementation just written is a mechanical check that cannot fail. The hollow check then reports a pass and the verification rule amplifies it. "Watch it fail once" is executable in this engine (run it, observe a nonzero exit) rather than aspirational. No effectiveness data. Kept for one bullet that is unusually good because it is *checkable*: before writing a broad catch, enumerate which unrelated failures it will now absorb. Note the deliberate split from `fix-the-cause` — that rule is the agent reacting to its own failed observation, this one is the error handling the agent writes into code. The closing bullet is load-bearing: without it the rule pulls against `change-scope` and produces defensively over-wrapped code. |
| `interface-craft` (absorbs `interface-design`, `interface-copy`) | Claude Code [`frontend-design`](https://github.com/anthropics/claude-code/tree/main/plugins/frontend-design) skill + the `<frontend_aesthetics>` snippet in [`claude-opus-4-5-migration`](https://github.com/anthropics/claude-code/tree/main/plugins/claude-opus-4-5-migration) | Anthropic ships this as a real skill and maintains a condensed prompt-snippet form of it, which is the closest thing to a field-tested version. The named default clusters (cream/serif/terracotta, near-black/acid accent, broadsheet hairline) are **time-sensitive calibration** — they describe where generated design converges today and should be re-checked rather than treated as permanent. Its `rendered-output-unseen` assist is local: runs called pages done that no look had ever rendered. |
| `feedback-loop` (absorbs `status-page`'s feedback clauses, `engagement-accountability`, `feedback-implementation-gate`) | this instance's own store of web-UI feedback | **Strongest evidence in the set — written, like every rule after it in this table, from observed failure rather than from an upstream source.** Every clause answers a complaint that is on the record, most of them repeated across unconnected projects: a read-only draft ("Why didn't you make the text field editable?!"), a question offering only Agree/Disagree ("that question cannot be answered with 'Agree' or 'Disagree'"), feedback that could not be revised before it was consumed (asked on ards seq 6 and 9 AND nanogeofeld seq 9), already-answered feedback still listed ("why do i still see *ALL* previous feedback?"), and generated documents not checkable in the UI (a standing instruction, ards seq 17). The two payload invariants it insists on — `feedback_cursor` and `documents` — had each already regressed in production by a run rebuilding its payload from scratch. Three clauses added 2026-09-02 come from REPORTS rather than from feedback rows, each named after the fault it prevents: the `WEB_AUTH_SOURCES` grant a publisher must hold before its first publish, with `gate.php?diag` as the way to tell a missing credential from a header the server ate (R1143, R1175 — one steward lost runs while every part of its publish path was correct; granting the secret fixed it on the first attempt); that `gate-file.php?p=` resolves against the hub DOCROOT, so a routine linking a path on its own disk publishes a 404 on a document the page says is ready (R1199); and that the shared kit at `<libraries_home>/web/steward/` has to be read to build against it, which every routine had been working around by writing itself a private helper script (R1160). That last one is also the rule's only `expects:` entry — `fs-read` on that directory — so the setup surface reports the missing root on every holder instead of each routine discovering it alone; an `fs-write: ["*"]` row rode beside it until it was checked against all seven holders and dropped, because a page is published through an upload channel and a routine's own dir is always writable. Four instructions added 2026-09-22 answer filed reports the same way: the shell's steer box takes the publisher's own `label`/`placeholder`, so the box asks the project's question instead of the generic one and nobody builds a second one above it (R1821); a question may mark at most one option `recommended`, which leads the row and pre-fills his box rather than sending for him (R1793, R1779); `put-state` answers with `emptied`, naming every section that had entries last time and has none now — an unintended one is a failed publish, because an empty section renders as nothing at all and a page once lost its whole template shelf under a publish that verified itself clean (R1822); and one editor at a time is the HOST's courtesy between readers, expiring on its own and never touching a routine, which publishes whole documents between runs rather than keystrokes (R1819, R1360). Beside them one statement of fact: the page stamps a control id with the project slug as it files, so a routine names a control whatever reads well and matches on the prefix when it reads the store back (R1800). The publishing half of that record lived in the `steward-publishing` permission until the hub's retirement (2026-10-28); what remains of it is the kit's contract file and the two publishing routines' own recipes. |
| `write-as-the-principal` (absorbs `ai-writing-tells`) | this instance's corrections | 11 tone corrections in 3 routines that held `ai-writing-tells`, plus the operator's explicit requests for first person, brevity and a voice learned from his edits. The rule states the principle; the `outbound-mail` permission doc names the checking tools. |
| `correspondence` (absorbs `email-thread-continuation`, `outbound-followthrough`) | this instance's record | Sent-folder mail missed, a WhatsApp voice message missed, Slack threads never read: a thread called silent that had been answered on another channel. |
| `ask-policy` (absorbs `suggestion-discipline`) | this instance's corrections | 12 corrections about access and do-it-yourself steps, plus requests for "options … with a short reasoning and a recommendation" — so a missing grant is requested at once and a question carries options plus one recommendation. |
| `problem-routing` | this instance's report ledger | Routing without closure re-routed handed-off work every triage pass (F492); the `unclosed-delivered-report` assist counts closures and answered rows (R2086). |
| `decision-record` | this instance's LEDGER practice | Its decision record is the finish summary's `**Process:**` part, which the engine files in `LEDGER.md` itself (P1); the rule asks for no ledger write, and the hand rotation it once taught is gone. Its one assist, `when-notes-outgrow-memory`, fires before a finish whose notes outgrew the memory. Two clauses are local too: a run wrote an untested mechanism into its record in the voice of a measurement and later runs obeyed it for days, so the summary separates what was measured from what was supposed; and a note at its size cap refused the correction of a claim a run had just refuted, so a full note is split rather than condensed. |
| `web-research` | this instance's record | Answers from stale training and rebuilt existing solutions; the rule adds prior art to fact-checking. |
| `git-checkpoint` | this instance's record | Held by conversations editing external repositories: an undo point before the first write to a dirty tree. |
| `outcome-first` | the 2026-10-17 investigation of freelance-radar and grants-radar | **Local and stark.** freelance-radar sent 89 applications over four months for zero interviews, and every judge — its Done when, its controls, self-audit's verdict "on_track" — read its own account; grants-radar found no new programme in 14 runs. The operator's complaints ("do you even send out applications?", "you need to get better") were each turned into more self-checking, and the turn-maximizing doctrine ("unspent budget is a defect") rewarded long runs. The rule says the outcome is the measure, a complaint about results is answered with results, and the budget is a backstop; its `outcome-questioned` assist (engine/assists/predicates.py) surfaces that at the moment a person's words question results. A default rule (`config.base.DEFAULT_RULES`). |
| `second-opinion` | [getpaseo/paseo](https://github.com/getpaseo/paseo)'s advisor/committee skills, via the operator's 2026-11-08 review (D279(b)) | **Argument, not effectiveness data** — no measurement accompanies the source, and this instance has none of its own yet, so it is carried on the reasoning. The reasoning is the same one `verify-independently` rests on, pushed one step further: Huang et al., [*LLMs Cannot Self-Correct Reasoning Yet*](https://arxiv.org/abs/2310.01798) show self-correction without external feedback is net NEGATIVE, and a second pass by the same model on the same context is self-correction wearing a reviewer's hat. What this rule adds is the FAMILY clause — two models of one lineage share their training and their characteristic errors, so their agreement adds confidence without adding information, which is exactly the failure a second opinion is bought to avoid. Deliberately narrowed to the UNRECALLABLE (a release, a closing verdict, a message that cannot be unsent), because on a reversible judgment a child run's time is spent for nothing the next run could not fix; and deliberately read-only, so the decision and its responsibility stay with the run. The "say where you disagreed" clause is what makes it checkable at all: agreement recorded without the delta is indistinguishable from never having asked. Bound to no routine on authoring — which routines hold it is the operator's call. |

## Evaluated and rejected

| candidate | why not |
|---|---|
| "Double-check your work before finishing" | The intervention the literature says is **net-negative** without external feedback (Huang et al. above). Shipped as `verify-independently` instead. |
| "Don't be sycophantic" | UK AISI's [*Ask Don't Tell*](https://www.aisi.gov.uk/blog/ask-dont-tell-reducing-sycophancy-in-large-language-models-2) found the explicit instruction was the **least effective method tested**. Sycophancy is RLHF-general ([Sharma et al.](https://arxiv.org/pdf/2310.13548)) and wants a structural fix, not a sentence. |
| Numeric confidence per finding | ECE > 0.377 (Xiong et al.). Asks for a number that looks like evidence and isn't. |
| Parallel tool calls | Not a RULE's job: a reply may chain several independent actions, run in order and stopped at the first failure (`engine/actions/chain.py`, D203), and the harness contract already teaches it — as does `read_file`'s `paths` batching. A rule saying it again would pay for the same prose twice. |
| "Reflect on tool results before proceeding" | Verbatim duplicate of the `say` contract ("what the last observation taught you + why this action"). Don't pay for it twice. |
| Plan-then-act / ReAct framing | The workflow-is-the-harness loop *is* ReAct ([Yao et al.](https://arxiv.org/abs/2210.03629)). Re-litigates a decision the engine enforces. |
| "Persist regardless of remaining context" | Anthropic's wording assumes automatic compaction and **no hard ceiling**. This engine has real enforced `max_turns` / `total_tokens` / `wall_clock_min`; pasting it produces a run that ignores the 85% warning and gets killed mid-edit. The useful half — don't wrap up on *context* grounds, compaction is automatic — is already in the harness contract. |
| Explanatory/Learning insight blocks as a global | Pedagogy for a human watching live; explicitly licenses longer output. Not a rule: a conversation's higher deliberation setting covers it. |
| Markdown minimization, frontend aesthetics | Domain skills, large, and the renderers here *want* structure. |
| Anything mined from `awesome-cursorrules` | No benchmarks, no ablations, no negative results in either direction; content is overwhelmingly "you are an expert in X" boilerplate — the canonical unevidenced ritual. |
| The `code-reviewer` agents' confidence gating (`pr-review-toolkit`, `feature-dev`) | Their headline instruction is "only report issues with confidence ≥ 80", scored 0–100. That **directly contradicts `audit-coverage`** ("find first, filter second"; "uncertainty is a label, not grounds for omission") and re-introduces the numeric-confidence pattern already rejected above. A rule that fights another shipped rule is worse than no rule. Only one idea survived, as a single `audit-coverage` bullet: separate what the change introduced from what it inherited. |
| `type-design-analyzer` | Four 1–10 ratings — the numeric pattern again. The underlying content ("make illegal states unrepresentable", constructor validation, immutability) is textbook material the model already applies; a rule's job is countering a tendency, not restating knowledge. |
| `code-simplifier` | Its scope-control content is `change-scope`; the rest is one project's TypeScript/React style guide. One line survived as a `change-scope` clause: explicit code beats compact code. |
| `plugin-dev/.../system-prompt-design.md` | Guidance for *humans* authoring prompts, not practice for an agent to follow. Its length advice (1,000–5,000 words) would produce a rule 5–10× this format and contradicts the central finding that the scarce resource is attention. Its "Plan → Execute → Verify → Report" skeleton is the plan-then-act framing already rejected. One idea is worth keeping for elsewhere: requiring an explicit "edge cases" section would suit generated **workflow patterns** (`lint/workflows.py` or the `generate` prompt), not rules. |

## Held candidates — good, but waiting on an observed failure

Applying this file's own growth rule rather than shipping everything that scored well:

- **`comment-rot`** (from `pr-review-toolkit/agents/comment-analyzer`) — the strongest held candidate,
  and the one with a genuinely architecture-specific hook: `edit_file` anchor-replaces *in place*,
  so the mechanic that makes revisions cost the diff instead of the document is exactly the mechanic
  that leaves a docstring describing code that no longer exists. Also targets the changelog-comment
  tendency ("added null check") that is near-universal in generated diffs. **Held** because no run
  has yet produced the failure, and three code-facing rules landing at once is more than the
  start-minimal rule supports. One decision away from shipping.
- **`local-convention`** (from `feature-dev/agents/code-architect`) — find the nearest existing
  analog and follow its shape before writing anything new. Real tendency to counter, but anecdotal
  evidence and largely already done by the target repo's own CLAUDE.md, which a routine reads anyway.
- **`codebase-orientation`** (from `feature-dev/agents/code-explorer`) — trace one execution path end
  to end instead of sampling files by name. After removing what `work-order` (when to stop
  looking) and `decision-record` (record it so the next run doesn't re-explore) already cover, the
  residue is one heuristic, and `read_file`'s `paths` batching is already taught by the harness
  contract.

## A note on how this survey was done

The first pass over the [Claude Code plugins repo](https://github.com/anthropics/claude-code/tree/main/plugins)
filtered it by *mechanism* — "which plugins inject prompt text at session start" — found the two
output-style hooks, and concluded the repo offered a pattern but no content. That was wrong, and
wrong in an instructive way: the largest body of reusable practice prose in that repo is in its
**skills and agent definitions**, not its hooks. `frontend-design` is a skill; the
`claude-opus-4-5-migration` plugin carries a `references/prompt-snippets.md` that is literally a
set of drop-in system-prompt fragments; `pr-review-toolkit` ships six specialized review lenses as
agent prompts.

The lesson generalizes to anyone extending this set: **survey by content, not by delivery
mechanism.** A hook, a skill, an agent definition and a slash command are four packaging formats
for the same underlying thing — prose that shapes how a model works — and filtering on the
packaging silently discards most of the material.

## How this set should grow

Anthropic's context-engineering guidance offers one operational heuristic worth adopting
wholesale: **start minimal and add instructions only in response to observed failures.** A rule
added because it sounds wise is indistinguishable, at write time, from one that works.

This instance can do better than taste, because a rule is named in a routine's recipe and
`status.json` already stamps `recipe_commit`: adding or removing one is a recipe version change,
so `run_health.py` buckets the runs before and after it and the Stats tab's spend series shows
what it cost. Judge a rule on outcome *and* spend together — the literature's clearest warning
about agent evaluation ([*AI Agents That Matter*](https://arxiv.org/abs/2407.01502)) is that
accuracy-only comparison produces agents that are needlessly complex and expensive.
