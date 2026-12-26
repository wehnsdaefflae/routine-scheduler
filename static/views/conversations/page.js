// The Conversations page in the run page's layout: the chat owns the main column, the conversation
// list is always the LEFT rail, phases/tasks/artifacts always the RIGHT one. On wide screens the
// rails sit fixed in the margins, then as sticky columns, and stack only on a narrow screen (CSS);
// both can be resized and hidden (lib/resizable.js). Without a slug the main column is the
// new-conversation form.

import { wireRunRail } from "/static/lib/resizable.js";
import { el } from "/static/lib/util.js";
import { show as notifyShow } from "/static/data/notify.js";
import { createConversationList } from "/static/views/conversations/list.js";
import { mountNewConversation } from "/static/views/conversations/new.js";
import { createThread } from "/static/views/conversations/thread.js";

const LIST_EVERY_MS = 20000;

export async function render(view, slug) {
  view.classList.add("conv-view");
  const listBody = el("div", { class: "pane-body" });
  const main = el("section", { class: "conv-main" });
  const railBody = el("div", { class: "pane-body" });
  const sideRail = el("details", { class: "run-rail left", open: true },
    el("summary", { class: "small" }, "conversations"), listBody);
  const artRail = el("details", { class: "run-rail", open: true },
    el("summary", { class: "small" }, "phases & artifacts"), railBody);
  artRail.hidden = !slug;
  view.append(sideRail, main, artRail);
  wireRunRail(sideRail, "left");
  wireRunRail(artRail, "right");

  const list = createConversationList(listBody, { view, current: slug });
  const onBus = (e) => {
    if (!sideRail.isConnected) return;     // left while mounting: the teardown is still on its way
    const ev = e.detail || {};
    if (ev.event === "run_finished" || ev.event === "run_started") list.load();
    // through the one owner of the notification tag, so several open tabs raise one notification
    if (ev.event === "run_finished" && ev.routine === slug && document.hidden) {
      notifyShow("conversation reply ready", (ev.summary || "").slice(0, 120),
                 { tag: `rsched-reply-${slug}`, href: `#/conversations/${slug}` });
    }
  };
  // before the first read: a run that starts or ends while the page mounts changes the list too
  window.addEventListener("rsched-bus", onBus);

  // before the thread: its rows are how the header knows whether this one has a branch family
  await list.load();
  let thread = null;
  if (slug) {
    thread = createThread(main, railBody, { slug, rows: list.rows, onListChanged: list.load });
    await thread.mount();
  } else mountNewConversation(main);

  const listTimer = setInterval(list.load, LIST_EVERY_MS);
  return () => {
    window.removeEventListener("rsched-bus", onBus);
    clearInterval(listTimer);
    thread?.dispose();
    list.dispose();
  };
}
