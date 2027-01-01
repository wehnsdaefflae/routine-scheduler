# The curated rules: provenance and evidence

Where each shipped general rule came from, how strong the evidence behind it is, and what was
evaluated and rejected, so the set grows on evidence instead of folklore. The rules themselves are
`library-seed/rules/*.md`; [rules and permissions](rules-permissions.md) says how a routine holds one.

## Why these are rules and not always-on prompt text

The alternative was one curated block appended to every composed prompt. It was rejected because:

- **The scarce resource is attention, not tokens.** A cached prompt makes more prose cheap, but every
  added instruction competes with the harness contract for adherence. Anthropic's guidance for recent
  models warns that prompts written for older ones "are often too prescriptive"; field advice from
  other coding agents says the same of long convention files.
- **Relevance belongs to a routine.** `audit-coverage` earns its place in an audit routine and is
  noise in a scraper. One block for all routines has to be written for what they have in common, which
  is where generic boilerplate comes from.
- **A rule is already that mechanism, chosen per routine.** It binds when `rules:` in the routine's
  `routine.yaml` names it, the run reads its prose with `read_rule`, and one that is not held costs
  nothing.

## Per-rule provenance

The twenty-nine rules, each with where its content came from. Nine were distilled from external guidance
and carry that evidence; the rest were written from this project's own record: the corrections its
operator gave and the reports its runs filed. A slug after "absorbs" is an earlier rule whose content
moved here.

### From external guidance

| rule | source | evidence |
|---|---|---|
| `evidence-discipline` | Anthropic, "ground progress claims"; absorbs the "nothing new" clause of `unexamined-is-not-clean`, the dated record of `reference-decay` and the gap clause of `fix-the-cause` | **The strongest here.** Anthropic reports that this wording "nearly eliminated fabricated status reports" on tasks designed to elicit them. Verified-or-not instead of a confidence score follows Xiong et al., [ICLR 2024](https://arxiv.org/abs/2306.13063): verbalized confidence is markedly overconfident (ECE > 0.377). The clause on observing from the claim's vantage is local (2026-09-22): two console defects shipped behind a server that answered 200, because the check was made from the server and not from the page. |
| `verify-independently` | Anthropic's verifier-subagent guidance and two papers; was `independent-verification` | **Strong and convergent.** Huang et al., [*LLMs Cannot Self-Correct Reasoning Yet*](https://arxiv.org/abs/2310.01798) (ICLR 2024): with no external feedback GPT-3.5 fixed 7.6% of wrong answers and broke 8.8% of correct ones. [Chain-of-Verification](https://arxiv.org/abs/2309.11495) (ACL Findings 2024) works in its factored form, where the check does not attend to the draft. Anthropic: verifiers with a fresh context outperform self-critique. Hence a mechanical check first, then a child run given the criteria and not the reasoning. |
| `fix-the-cause` | [Reflexion](https://arxiv.org/abs/2303.11366) for the failure half; absorbs `error-recovery`, `intent-inference`, `root-cause-fix` | **Real, with heavy caveats.** 91% against 80% pass@1 on HumanEval, but it depends on ground-truth tests and hurts on MBPP (80.1% to 77.1%). So the rule reacts to a real error signal and changes route at the second failure of one step, never as free-floating reflection. The correction half is local: requests to persist a lesson recurred within a day, so the fix is installed where the next run reads it, in the same run. |
| `work-order` | Anthropic, "commit to an approach", and the risk-first strategy of [bitkentech/shipsmooth](https://github.com/bitkentech/shipsmooth) (Apache 2.0); absorbs `decision-commitment`, `risk-first` | **Argument, no effectiveness data.** The chance that the approach is wrong peaks before anything runs, and polish spent before that is paid for twice. It counters a tendency: models take a plan's reading order for its risk order. The hardening bullets keep it from being read as permission to ship scaffolding. |
| `change-scope` | Anthropic's anti-over-engineering guidance and [DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail) at `356918eba965ee1eac64bd3a7f0dd02108350de5` (MIT); absorbs `change-restraint`, `ponytail`, `reference-decay` | **Anecdotal**; named model tendencies. Ponytail contributes the order in which to reach for an implementation: standard library, platform, installed dependency, then new code. The clause on finishing a removal is local: prose naming things a change had deleted was the commonest drift the audits found. |
| `audit-coverage` | Anthropic, "coverage not filtering"; absorbs `review-recall`, `unexamined-is-not-clean` | Anthropic reports measurable recall and precision shifts in internal evaluations. A literal-minded model reads "don't nitpick" as licence to suppress real findings. Stating the denominator is local: a narrowed scan reported as "all clear" read exactly like a clean one. |
| `make-failure-visible` | `pr-test-analyzer` and `silent-failure-hunter` of [`pr-review-toolkit`](https://github.com/anthropics/claude-code/tree/main/plugins/pr-review-toolkit); absorbs `test-design`, `failure-visibility` | **No effectiveness data.** It closes a hole under `verify-independently`: a test that asserts the implementation just written is a mechanical check that cannot fail. "Watch it fail once" and "name the unrelated failures a broad handler would absorb" are kept because both can be checked. Its last bullet keeps it from producing defensively wrapped code against `change-scope`. |
| `interface-craft` | Claude Code's [`frontend-design`](https://github.com/anthropics/claude-code/tree/main/plugins/frontend-design) skill and the aesthetics snippet of [`claude-opus-4-5-migration`](https://github.com/anthropics/claude-code/tree/main/plugins/claude-opus-4-5-migration); absorbs `interface-design`, `interface-copy` | Anthropic ships both, the closest thing to a field-tested version. The default looks it names describe where generated design converges today and need re-checking as models change. Its `rendered-output-unseen` assist is local: pages were called done that no look had ever rendered. |
| `second-opinion` | the advisor and committee skills of [getpaseo/paseo](https://github.com/getpaseo/paseo), reviewed 2026-11-08 | **Argument, no effectiveness data.** It takes the reasoning of `verify-independently` a step further: a second pass by the same model on the same context is self-correction in a reviewer's hat. What it adds is a different model family, since two models of one lineage share their characteristic errors. It is narrowed to judgments that cannot be taken back, and read-only, so the decision stays with the run. |

### From this project's own record

The clauses every rule gained after its first version come from here too: each generalizes a correction
or a failure observed while the rule was held, without naming whose it was.

| rule | what it answers |
|---|---|
| `feedback-loop` (absorbs `engagement-accountability`, `feedback-implementation-gate`) | Recurring complaints about published pages, across unconnected projects: feedback already answered was still listed, a question offered only answers that did not fit it, and publishes that rebuilt their payload lost the `feedback_cursor` that marks what was read. |
| `write-as-the-principal` (absorbs `ai-writing-tells`) | Eleven tone corrections in three routines that already held the earlier rule, and explicit requests for first person, brevity and a voice learned from edits. A detector's score is no gate: rewriting to chase one left the text reading as machine-written. The rule states the principle; the `outbound-mail` permission says the checking tools are optional. |
| `correspondence` (absorbs `email-thread-continuation`, `outbound-followthrough`) | A thread was called silent that had been answered on another channel: sent-folder mail missed, a voice message missed, shared threads never read. |
| `ask-policy` (absorbs `suggestion-discipline`) | Twelve corrections about access and do-it-yourself steps, and requests for options with short reasoning and a recommendation. |
| `decision-card` | Split out of `ask-policy`, which held both when to ask and how to write the card. Its evidence is the shape of the cards themselves: a median question running past 1,500 characters, four in five carrying no recommendation, and near-total acceptance of what routines proposed — the failure mode of a card that is scanned rather than weighed. A default rule since the split, so a new routine is born holding it. |
| `problem-routing` | Work that was routed without being closed was routed again at every triage. Its `unclosed-delivered-report` assist reads whether a hand-off was answered (F492). |
| `decision-record` | Lessons were paid for twice. Its record is the `**Process:**` part of the finish summary, which the engine files in `LEDGER.md`. Two clauses are local: an untested mechanism written in the voice of a measurement was obeyed by later runs, and a note at its size cap refused the correction of a claim just refuted. |
| `web-research` | Answers from stale training, and existing solutions rebuilt from scratch. |
| `git-checkpoint` | Edits to a project repository with uncommitted work and no undo point. |
| `outcome-first` | An investigation of two routines on 2026-10-17. One sent 89 applications in four months for no interview, while its Done when, its controls and the audit all read its own account as on track; the other found nothing new in 14 runs. Complaints about results had each been answered with more self-checking. Its `outcome-questioned` assist speaks at the moment a person asks about results. |
| `before-you-send` | Messages that had already gone out were proposed again, and a run's own sends in a thread were credited to the user, so replies were suppressed. A send the transport had refused was recorded as sent. |
| `open-threads` | Drafts lay in a folder nobody opened that day, questions to the user were counted nowhere, and a reminder that listed next steps read as work handed back. |
| `outgoing-draft` | Drafts were announced and not shown, a channel named after a hold was read as a go, and dates were offered that the user had never given. |
| `text-for-its-reader` | Defects the voice rule does not cover: transliterated characters, local paths, disclaimers to a colleague, and an interest worded as a promise. |
| `unconfirmed-send` | The exception to `outgoing-draft`: correspondence in volume stalled while each message waited for an edit. The user gives the rule to a routine, and no other routine borrows it. |
| `scam-tarpit` | A choice of policy, not a repaired failure: what a run does with a recognized scam, and what the stalling may never cost the user. |
| `scope-of-a-go` | An approval given for one batch was used to confirm a much larger list that a tool had held back for a person. |
| `conclusion-scepticism` | Conclusions that fitted everything known were built on and turned out wrong, most often a blocker nobody had tested. It precedes `verify-independently`: that rule checks a deliverable, this one a belief. |
| `resource-economy` | Long steps died at their window with nothing written down and were started again in the same shape. |
| `watch-it-move` | Animations were judged from their source or from one frame. It is `interface-craft`'s "look at what you built" for a deliverable that has a duration. |

`before-you-send`, `open-threads` and `outgoing-draft` state in full what `correspondence` states in
brief. Hold `correspondence` where a routine writes to people now and then, and the three where
writing to people is its work.

Eight of the twenty-nine are the default a new routine holds: `DEFAULT_RULES` in
`src/rsched/config/base.py`.

## Evaluated and rejected

| candidate | why not |
|---|---|
| "Double-check your work before finishing" | Net-negative without external feedback (Huang et al. above). `verify-independently` ships instead. |
| "Don't be sycophantic" | UK AISI's [*Ask Don't Tell*](https://www.aisi.gov.uk/blog/ask-dont-tell-reducing-sycophancy-in-large-language-models-2) found the explicit instruction the least effective method tested. Sycophancy comes from training ([Sharma et al.](https://arxiv.org/pdf/2310.13548)) and wants a structural fix. |
| Numeric confidence per finding | ECE > 0.377 (Xiong et al.). It asks for a number that looks like evidence and is not. |
| Parallel tool calls | Not a rule's job: a reply may chain several independent actions (`src/rsched/engine/actions/chain.py`), and the harness contract teaches it. What `resource-economy` adds is conduct: read every result, and keep the steps separable. |
| "Reflect on tool results before proceeding" | Duplicates the `say` contract, which asks what the last observation taught and why this action follows. |
| Plan-then-act or ReAct framing | The workflow-is-the-harness loop is ReAct ([Yao et al.](https://arxiv.org/abs/2210.03629)). It reopens a decision the engine enforces. |
| "Persist regardless of remaining context" | Anthropic's wording assumes no hard ceiling. This engine enforces one (`max_turns` / `total_tokens` / `max_wall_clock_min`), and a run told to ignore it is cut off in the middle of an edit. |
| Explanatory or learning insight blocks | Teaching for a person watching live, which licenses longer output. A conversation's deliberation setting covers it. |
| Markdown minimization | The renderers here want structure. |
| Anything mined from `awesome-cursorrules` | No benchmarks, no ablations, no negative results; mostly "you are an expert in X" boilerplate. |
| Confidence gating of the `code-reviewer` agents (`pr-review-toolkit`, `feature-dev`) | "Only report issues with confidence ≥ 80" contradicts `audit-coverage` and brings back numeric confidence. A rule that fights another shipped rule is worse than none. One idea survived in `audit-coverage`: separate what a change introduced from what it inherited. |
| `type-design-analyzer` | Four ratings from 1 to 10, the numeric pattern again. The content is textbook material the model already applies; a rule counters a tendency rather than restating knowledge. |
| `code-simplifier` | Its scope control is `change-scope`; the rest is one project's style guide. One clause survived there: explicit code beats compact code. |
| `system-prompt-design.md` of `plugin-dev` | Guidance for people writing prompts. Its length advice (1,000–5,000 words) contradicts the finding that attention is the scarce resource. |

## Held candidates

Good candidates that wait for an observed failure, under the growth rule below:

- **`comment-rot`** (from `comment-analyzer` in `pr-review-toolkit`). `edit_file` replaces an anchor in
  place, so the mechanic that makes a revision cost the diff also leaves a docstring describing code
  that no longer exists. No run has produced the failure yet.
- **`local-convention`** (from `code-architect` in `feature-dev`). Find the nearest existing analog and
  follow its shape. The evidence is anecdotal, and `change-scope` and a repository's own `CLAUDE.md`
  cover most of it.
- **`codebase-orientation`** (from `code-explorer` in `feature-dev`). Trace one execution path end to end
  instead of sampling files by name. What `work-order` and `decision-record` leave of it is one
  heuristic.

## How this set should grow

**Start minimal, and add a rule only in response to an observed failure.** A rule added because it
sounds wise cannot be told, when it is written, from one that works.

- **Survey by content, not by delivery mechanism.** A hook, a skill, an agent definition and a slash
  command are four packages for the same thing, prose that shapes how a model works. Filtering a
  source by its packaging discards most of the material.
- **Judge a rule on its effect.** Every run records the rules it held and a hash of each one's text, so
  adding, dropping or rewording a rule is a change its runs can be compared across
  (`src/rsched/measures/changes/keys.py`). `rsched rule-replay` re-decides past turns under a
  candidate text before it ships.
- **Read outcome and spend together.** [*AI Agents That Matter*](https://arxiv.org/abs/2407.01502) warns
  that comparing accuracy alone produces agents that are needlessly complex and expensive.
