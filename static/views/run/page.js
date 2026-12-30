// The run page: one run's transcript, live while it runs, with its head and controls above, the
// message box below and the rail beside it. This module mounts the parts and hands each what the
// run's live tail carries; `?sub=N` in the URL opens a child run's transcript in place of the run's.

import { attentionBlock } from "/static/components/decisions/attention.js";
import { questionPanel } from "/static/components/decisions/question-panel.js";
import { createTranscript } from "/static/components/transcript/transcript.js";
import { waitingLabel } from "/static/components/transcript/waiting-label.js";
import { api } from "/static/data/api.js";
import { liveTail } from "/static/data/live-tail.js";
import { loadQuestions } from "/static/data/questions-store.js";
import { trace } from "/static/data/trace.js";
import { followScroll } from "/static/lib/follow.js";
import { fmtTokens } from "/static/lib/format.js";
import { remount } from "/static/lib/router.js";
import { TERMINAL, WORKING } from "/static/lib/states.js";
import { busy, el, emptyState, skeleton } from "/static/lib/util.js";
import { createChildTabs } from "/static/views/run/child-tabs.js";
import { createRunComposer } from "/static/views/run/composer.js";
import { createRunControls } from "/static/views/run/controls.js";
import { createRunHead } from "/static/views/run/head.js";
import { createDeliberationSwitch, createModelSwitch } from "/static/views/run/live-settings.js";
import { mountOtherRuns } from "/static/views/run/other-runs.js";
import { createPlanStrip } from "/static/views/run/plan-strip.js";
import { createRunRail } from "/static/views/run/rail.js";
import { createUnreadStrip } from "/static/views/run/unread-strip.js";

const REMOUNT_MS = 800;           // how soon an ended run accepted back to life is live
const SYNC_QUESTIONS_MS = 1500;   // after the transcript's first page has been drawn

/** What a run started by hand with a brief is FOR: it answers for that instead of its recipe's Done
 *  when, so the brief leads the page. */
function briefLine(brief) {
  return el("div", { class: "run-brief-line", "data-run-brief": "" },
    el("span", { class: "rb-label" }, "brief"),
    el("span", { class: "rb-text prose" }, brief),
    el("span", { class: "faint small" },
      "— started by hand; this run answers for it instead of its recipe's Done when"));
}

/** Keep the newest message in view: `{ node, down() }`. Scrolling up pauses it and scrolling back to
 *  the end resumes it; the checkbox shows which, and is the way to say so by hand. */
function createFollow() {
  const box = el("input", { type: "checkbox", checked: true });
  const down = () => { if (box.checked) window.scrollTo(0, document.body.scrollHeight); };
  box.onchange = down;
  return {
    node: el("label", { class: "row small", style: "gap:6px" },
      box, el("span", {}, "Follow the newest message")),
    down,
    watch: () => followScroll({ margin: 60, pause: () => { box.checked = false; },
                                resume: () => { box.checked = true; } }),
  };
}

/** Keep the transcript's answer forms to the questions still open: one answered elsewhere closes here
 *  at once, one settled since the run asked it as soon as the list is read. Returns its teardown. */
function syncQuestions(slug, transcript) {
  let mounted = true;
  const onBus = ({ detail }) => {
    if (detail?.event === "question_answered") {
      transcript.closeQuestion(detail.qid, "✅ answered (queued for the next run)");
    }
  };
  window.addEventListener("rsched-bus", onBus);
  const timer = setTimeout(async () => {
    try {
      const { items, at } = await loadQuestions();
      if (!mounted) return;
      transcript.reconcileQuestions(
        new Set(items.filter((q) => q.routine === slug && !q.answered).map((q) => q.qid)), at);
    } catch { /* the forms stay open; answering a settled one says so */ }
  }, SYNC_QUESTIONS_MS);
  return () => {
    mounted = false;
    clearTimeout(timer);
    window.removeEventListener("rsched-bus", onBus);
  };
}

/** Render the run `runId` (`<slug>:<start>`) into `view`. */
export async function render(view, runId, query = {}) {
  const [slug, ts] = runId.split(":");
  const runUrl = `/api/runs/${runId}`;
  // "" until the first read; a run whose state is unknown counts as live
  let state = "";
  const isLive = () => !TERMINAL.has(state);
  let disposed = false;
  // remount() re-renders whatever route is CURRENT, so it must not fire once the reader has left
  const remountSoon = () => setTimeout(() => { if (!disposed) remount(); }, REMOUNT_MS);

  const head = createRunHead({ slug, ts });
  const controls = createRunControls(runId, { onReopened: remountSoon });
  const unread = createUnreadStrip(runId);
  const composer = createRunComposer(runId, { onContinued: remountSoon, onSent: unread.refresh });
  const plan = createPlanStrip(runId);
  const follow = createFollow();
  const briefBox = el("div", {}), questionBox = el("div", {}), waitingBox = el("div", { class: "mt" });
  const mainBox = el("div", { class: "mt" }, skeleton(["100%", "80%", "100%"]));
  // what every transcript on this page is given
  const transcriptOptions = { isLive, slug, runId, onRefer: composer.setRef,
    fileUrl: (rel) => `${runUrl}/file?path=${encodeURIComponent(rel)}` };
  const children = createChildTabs(runId, { transcript: transcriptOptions, onGrow: follow.down,
    onSelect: () => {
      mainBox.hidden = children.selected() != null;   // hidden, not ended: its tail goes on
      showWaiting();
    } });

  view.classList.add("run-view");   // the stylesheet lays main column and rail out by it
  view.append(el("section", { class: "run-main" }, head.node, briefBox, plan.node, questionBox,
    children.bar, mainBox, children.box, waitingBox, unread.node, composer.node));
  head.controls.append(...controls.inHead);
  mountOtherRuns(head.nav, { slug, runId });
  const rail = createRunRail(view, { slug, runId, isLive });

  const modelSpan = el("span", {}), usageSpan = el("span", {});
  const model = createModelSwitch(runId, modelSpan);
  const deliberation = createDeliberationSwitch(runId);
  head.menu.append(el("div", { class: "row" }, controls.inMenu), model.node, deliberation.node,
    follow.node,
    el("div", { class: "run-details muted small" }, modelSpan, el("div", {}, "Tokens ", usageSpan)));

  // What the run waits on, at the foot of ITS transcript: a child's is read, not live.
  let pendingAction = null;
  function showWaiting() {
    const waiting = WORKING.has(state) && children.selected() == null;
    waitingBox.replaceChildren(...(waiting ? [busy(waitingLabel(pendingAction))] : []));
  }

  let shownQid = null;
  function showQuestion(q) {
    const qid = q?.qid ?? null;
    if (qid !== shownQid) trace("run-question", qid || "none", state);
    shownQid = qid;
    questionPanel(questionBox, q);
  }

  /** Paint what the run's detail and every state event of its tail carry alike. */
  function showState(s) {
    state = s.state;
    head.setState(state, s.updated);
    controls.setState(state);
    composer.setEnded(!isLive());
    unread.setEnded(!isLive());
    deliberation.node.hidden = !isLive();   // an ended run has no turn left to re-level
    if (s.usage) usageSpan.textContent = fmtTokens(s.usage);
    if (s.model) model.setModel(s.model);
    showQuestion(s.question);
    showWaiting();
    follow.down();
  }

  let detail;
  try { detail = await api(runUrl); }
  catch (err) {
    mainBox.replaceChildren(emptyState("✕", "Run not found",
      `${err.message} — it may have been pruned by retention.`));
    rail.stop();
    plan.stop();
    unread.stop();
    head.stop();
    return null;
  }
  head.setHome(detail.home);
  rail.openHome(detail);
  if (detail.home === "routine") composer.offerRecipe();
  if (detail.brief) briefBox.append(briefLine(detail.brief));
  // what the run has for the operator leads its narrative; nothing for them draws nothing
  mainBox.replaceChildren(...[attentionBlock(detail.attention)].filter(Boolean));
  const transcript = createTranscript(mainBox, { ...transcriptOptions,
    answer: (qid, text, decision, attachments = []) =>
      api(`/api/questions/${qid}/answer`, { method: "POST",
        body: decision ? { decision } : { text, ...(attachments.length ? { attachments } : {}) } }),
    loadSub: (n, offset) => api(`${runUrl}/transcript?sub=${n}&offset=${offset}`),
    // the TURN travels, so a cancel never lands on the call after the one the reader was looking at
    cancelAction: (turn) => api(`${runUrl}/cancel-action`, { method: "POST", body: { turn } }) });
  const stopQuestions = syncQuestions(slug, transcript);

  showState(detail);
  if (detail.deliberation) deliberation.setLevel(detail.deliberation);
  // where "Change through Revise recipe" on a routine's page lands
  if (query.revise === "1" && detail.home === "routine" && !isLive()) composer.focusRecipe();

  function onEvent(ev) {
    if (["assistant_action", "observation", "finish"].includes(ev.type)) {
      pendingAction = ev.type === "assistant_action" ? ev.payload : null;
      showWaiting();
    }
    if (ev.type === "child_start" && ev.payload) children.add(ev.payload.n, ev.payload.label);
    rail.onEvent(ev);
    transcript.add(ev);
    if (children.selected() == null) follow.down();
  }
  // One tail for the life of the page, whichever transcript is being read.
  const tail = liveTail({
    page: (offset) => `${runUrl}/transcript?offset=${offset}`,
    events: (offset) => `${runUrl}/events?offset=${offset}`,
    onEvent,
    onState: (s) => {
      showState(s);
      plan.refresh();   // the run edits its plan as it advances
      unread.refresh();   // it reads its messages between two steps
      rail.onState(s);
    },
    onStatus: head.setStream,
    onGone: () => head.setStream("ended"),
  });
  children.open(detail.subruns || [], query.sub);
  const stopFollow = follow.watch();

  return () => {
    disposed = true;
    tail.stop();
    children.stop();
    head.stop();
    rail.stop();
    plan.stop();
    unread.stop();
    transcript.destroy();
    stopQuestions();
    stopFollow();
  };
}
