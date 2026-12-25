// A child run's line in its parent's transcript, unfolding into the child's own conversation.

import { pollWhileLive } from "/static/lib/poll.js";
import { el } from "/static/lib/util.js";

const POLL_MS = 3000;

/** The line `head` of child run `n`, with `extra` (its summary) under it. Opening it the first time
 *  mounts the child's transcript — `mountChild(box)` returns it — and reads it through
 *  `loadSub(n, offset)`, which resolves `{ events, offset }`; it stays current while the run
 *  `isLive()` and the fold is open. Without `loadSub` the line folds only what it was given. */
export function childFold({ n, head, extra = null, loadSub, isLive, mountChild }) {
  if (!loadSub) {
    return extra ? el("details", { class: "obs-collapse" }, el("summary", {}, head), extra)
                 : el("span", {}, head);
  }
  const details = el("details", { class: "obs-collapse" },
    el("summary", {}, `${head} · conversation`), extra);
  let mounted = false;
  details.addEventListener("toggle", () => {
    if (!details.open || mounted) return;
    mounted = true;
    const box = el("div", { class: "subtranscript" });
    details.append(box);
    const child = mountChild(box);
    let offset = 0;
    pollWhileLive(details, async (mayPaint) => {
      // A folded child is not kept current, but the read after the run ended is the last there is.
      if (!details.open && isLive?.()) return;
      const page = await loadSub(String(n), offset);
      if (!mayPaint()) return;
      offset = page.offset;
      for (const ev of page.events) child.add(ev);
    }, { isLive, everyMs: POLL_MS });
  });
  return details;
}
