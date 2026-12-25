// The Messages page's two readings of what the fleet DID, above the item list and outside its
// filters: the hook stream, and every run across every routine. The feed is lazy, because once
// started it polls while anything runs; the hook panel is one read a minute and starts at once.

import { el, storage } from "/static/lib/util.js";
import { activityFeed } from "/static/views/messages/activity-feed.js";
import { hookActivityPanel } from "/static/views/messages/hook-activity.js";

const ACTIVITY_KEY = "rsched_messages_activity";

/** `{ nodes, dispose }`: the panels in render order, and what stops every poll and listener they
 *  armed — for the view's own teardown. */
export function messagesPanels() {
  const hooks = hookActivityPanel();
  hooks.start();

  // collapsed unless this browser last left it open
  const feed = activityFeed({ isOpen: () => activityPanel.open });
  const activityPanel = el("details", { class: "panel mt activity-panel",
    ...(storage.get(ACTIVITY_KEY) === "open" ? { open: true } : {}) },
    el("summary", {}, "activity — every run across every routine"), feed.node);
  activityPanel.addEventListener("toggle", () => {
    storage.set(ACTIVITY_KEY, activityPanel.open ? "open" : "closed");
    if (activityPanel.open) feed.start();
  });
  if (activityPanel.open) feed.start();

  return {
    nodes: [hooks.node, activityPanel],
    dispose() { feed.dispose(); hooks.dispose(); },
  };
}
