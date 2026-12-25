// The global event stream (`/api/events`), re-dispatched on the window as `rsched-bus` events: the
// one subscription behind every view's live refresh, the badges and the run toasts. A handler reads
// `event.detail.event`; the daemon publishes run_started, run_state, run_finished, llm_task,
// llm_process and question_answered, and `reconnect` is minted here.

import { backoffMs, liveStream } from "/static/data/live-stream.js";

const announce = (detail) => window.dispatchEvent(new CustomEvent("rsched-bus", { detail }));

/**
 * Open the stream and keep it open, for the life of the page. `onLink(up)` follows the connection,
 * `onEvent(event)` sees each daemon event before the rest of the page does.
 *
 * A reconnect mints a new stream, because a ticket opens one socket and none outlives the daemon.
 * It then announces `reconnect`, so every view catches up over REST on what it may have missed —
 * but not on the FIRST open, when each view has just loaded its own data.
 */
export function startBus({ onLink, onEvent }) {
  let source = null, timer = null, retry = 0, opened = false;
  function connect() {
    source = liveStream("/api/events", {
      bus: (event) => {
        retry = 0;   // a delivered event proves the stream healthy
        onEvent(event);
        announce(event);
      },
      onopen: () => {
        retry = 0;
        onLink(true);
        if (opened) announce({ event: "reconnect" });
        opened = true;
      },
      onerror: () => {
        onLink(false);
        source?.close();
        source = null;
        clearTimeout(timer);
        timer = setTimeout(connect, backoffMs(retry));
        retry += 1;
      },
    });
  }
  connect();
}
