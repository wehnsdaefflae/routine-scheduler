// One open conversation: its detail read, the header, chat, composer and rail built from it, and the
// live tail that keeps them current. A conversation is ONE run, resumed in place: a message into a
// live reply is picked up by it, one into a finished reply wakes the same run again — so a send
// resumes the existing tail, and only a send that landed in a DIFFERENT run remounts the thread.

import { questionPanel } from "/static/components/decisions/question-panel.js";
import { api } from "/static/data/api.js";
import { liveTail } from "/static/data/live-tail.js";
import { loadQuestions, subscribeQuestions } from "/static/data/questions-store.js";
import { followScroll } from "/static/lib/follow.js";
import { newestRead } from "/static/lib/latest.js";
import { navigate } from "/static/lib/router.js";
import { TERMINAL, WORKING } from "/static/lib/states.js";
import { busy, chip, el, emptyState } from "/static/lib/util.js";
import { branchSectionBody } from "/static/views/conversations/branch-rail.js";
import { familyOf } from "/static/views/conversations/branches.js";
import { createChat } from "/static/views/conversations/chat.js";
import { createComposer } from "/static/views/conversations/composer.js";
import { createEcho } from "/static/views/conversations/echo.js";
import { renderHead } from "/static/views/conversations/head.js";
import { prefillNewConversation } from "/static/views/conversations/new.js";
import { finalOffer } from "/static/views/conversations/playbook-row.js";
import { buildConversationRail } from "/static/views/conversations/rail.js";
import { flagRefusal, forkAt, rewindTo } from "/static/views/conversations/reply-acts.js";

//: how long after a send the woken run has to exist before the thread reads it
const REATTACH_MS = 700;

//: the observations that change what the rail's files card shows
const FILE_KINDS = new Set(["read_file", "view_image", "write_file", "edit_file"]);

/** Where the thread's file links point. A reply shows the files the RUN touched — a screenshot under
 *  `state/`, a page it fetched — and only the run route serves those: it opens what the routine may
 *  read (the conversation dir, the run dir, the granted read roots), while
 *  `/api/conversations/<slug>/file` is the artifact panel's door and serves `artifacts/` and
 *  `attachments/` alone. Before the first run exists there is no run to ask, and that door is all
 *  there is. */
function fileRoute(runId, slug, rel) {
  const q = `?path=${encodeURIComponent(rel)}`;
  return runId ? `/api/runs/${encodeURIComponent(runId)}/file${q}`
    : `/api/conversations/${encodeURIComponent(slug)}/file${q}`;
}

/** The conversation `slug` in `main`, with its rail in `railHost`. `rows()` is the conversation list
 *  as last read (the branch family is derived from it), `onListChanged()` re-reads it. Returns
 *  `{ mount, dispose }`; after `dispose()` no mount still on its way arms anything. */
export function createThread(main, railHost, { slug, rows, onListChanged }) {
  const reads = newestRead();
  const echo = createEcho(slug);   // outlives a remount: the message it shows is still queued
  const teardowns = [];

  function unmount() {
    for (const stop of teardowns.splice(0)) { try { stop(); } catch { /* already gone */ } }
  }

  async function mount() {
    const isNewest = reads.begin();
    if (!isNewest()) return;       // disposed: a remount after a send can outlive the view
    unmount();
    let detail;
    try { detail = await api(`/api/conversations/${slug}`); }
    catch (err) {
      if (isNewest()) {
        main.replaceChildren(emptyState("✕", "Conversation not found", err.message));
      }
      return;
    }
    // the router detaches a view that is left before it can dispose it, and a thread built then would
    // begin a dozen reads and a live tail for nobody
    if (isNewest() && main.isConnected) build(detail);
  }

  /** Render the thread from its detail read. Each part's stop is registered as the part is made, so a
   *  render that throws half-way leaves nothing running. */
  function build(detail) {
    const family = () => familyOf(rows(), slug);
    let state = detail.state;
    const isLive = () => !TERMINAL.has(state);
    let tail = null;

    const stateChip = chip(state, state);
    const head = el("div", { class: "conv-head" });
    // made before the header, whose lineage read fills it; the rail then gives it its place
    const branchBody = branchSectionBody();
    const branchBar = renderHead(head, detail, stateChip,
      { slug, isLive, onListChanged, family, railBody: branchBody });
    teardowns.push(branchBar.stop);
    const chatBox = el("div", { class: "conv-chat" });
    const ending = finalOffer(slug, detail);
    const waiting = el("div", {}), questionBox = el("div", {});
    const composer = createComposer({ slug, detail,
      onSent: (sent, text) => {
        if (!sent.command) echo.show(text, sent.id);
        if (sent.delivery === "mid-run") return;          // the live tail carries it
        const sameRun = tail && sent.run_id === detail.run_id;
        setTimeout(sameRun ? () => tail.resume() : mount, REATTACH_MS);
      },
      onBackgroundStarted: () => rail.bgTasks.refresh() });
    // the echo sits after the chat, whose history streams in later than the echo is shown
    main.replaceChildren(head, chatBox, ending.node, echo.node, waiting, questionBox, composer.node);

    const rail = buildConversationRail(railHost, { slug, detail, branchBody, isLive, family: family() });
    teardowns.push(rail.stop);

    const chat = createChat(chatBox, {
      slug, isLive,
      answer: (qid, text, decision, attachments = []) => api(`/api/questions/${qid}/answer`,
        { method: "POST", body: decision ? { decision }
          : { text, ...(attachments.length ? { attachments } : {}) } }),
      loadSub: (n, offset) => api(`/api/runs/${detail.run_id}/transcript?sub=${n}&offset=${offset}`),
      fileUrl: (rel) => fileRoute(detail.run_id, slug, rel),
      onArtifact: () => rail.artifacts.poke(),
      openArtifact: (path) => rail.artifacts.openPath(path),
      onRefer: composer.setRef,
      onFork: (lastUserText) => {
        prefillNewConversation(lastUserText);
        navigate("#/conversations");
      },
      onBranch: (turn) => forkAt(slug, turn, { isLive, name: detail.title || slug }),
      onRewind: (turn) => rewindTo(detail.run_id, turn, { isLive }),
      onFlag: (reply) => flagRefusal(detail.run_id, reply, { isLive,
        catalog: detail.catalog || [], catalogMeta: detail.catalog_meta || {} }),
    });
    teardowns.push(() => chat.destroy());
    // A conversation is resumed in place and the thread shows its NEWEST run, so a question still
    // open from an earlier one has a card on the Decisions page and nothing where the person is
    // sitting. The store already lists every open decision with its owner: hand this thread's to
    // the chat, which draws the same bubble it draws for a question of this run.
    const openQuestions = (snap) => chat.showOpenQuestions(
      (snap?.items || []).filter((q) => q.routine === slug));
    teardowns.push(subscribeQuestions(openQuestions));
    loadQuestions().then(openQuestions)
      .catch(() => { /* the chat stands; the next list that is read brings them */ });
    // The first message became instruction.md, so no transcript event carries it.
    if (detail.instruction?.trim()) {
      chat.add({ type: "user_injection", payload: { text: detail.instruction.trim() } });
    }

    function setState(next) {
      state = next;
      stateChip.textContent = next;
      stateChip.className = `chip ${next}`;
      const working = WORKING.has(next);
      waiting.replaceChildren(
        ...(working ? [busy(next === "queued" ? "queued for a slot…" : "working…")] : []));
      // a conversation loops, so the graph lights the reply cycle's node, not a workflow phase
      rail.phaseGraph.setPhase(working ? "working" : "waiting for you");
      composer.setLive(isLive());
      if (!isLive()) {
        chat.finishOpenFold();
        rail.refreshAfterReply();
      }
      rail.bgTasks.refresh();      // a finished detached task wakes the conversation
      branchBar.refresh();
    }
    setState(state);

    if (!detail.run_id) return;   // created but never fired

    let following = true;         // paused while the reader is scrolled up
    tail = liveTail({
      page: (offset) => `/api/runs/${detail.run_id}/transcript?offset=${offset}`,
      events: (offset) => `/api/runs/${detail.run_id}/events?offset=${offset}`,
      onEvent: (ev) => {
        echo.settle(ev);
        chat.add(ev);
        if (following) window.scrollTo(0, document.body.scrollHeight);
        if (ev.type === "finish") ending.refresh(ev.payload?.final === true);
        if (ev.type === "child_start" || ev.type === "child_end") rail.subRunTree?.poke();
        if (ev.type === "observation" && FILE_KINDS.has(ev.payload?.kind)) rail.fileActivity?.poke();
      },
      onState: (s) => { setState(s.state); questionPanel(questionBox, s.question); },
      onGone: () => setState("finished"),
    });
    teardowns.push(() => tail.stop(), followScroll({
      pause: () => { following = false; },
      resume: () => { following = true; },
    }));
  }

  return { mount, dispose() { reads.dispose(); unmount(); } };
}
