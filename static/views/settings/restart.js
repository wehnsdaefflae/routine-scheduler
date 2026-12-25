// Settings → Server, the graceful restart: asked for in two clicks, then watched until the process
// is back. A pending request outlives the page, so the panel resumes watching one it finds.

import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { pollUntil } from "/static/lib/poll.js";
import { panelSection, showOutcome } from "/static/views/settings/panel.js";
import { act, el, toast, toastError, when } from "/static/lib/util.js";

const POLL_MS = 2000, WATCH_FOR_MS = 180_000;

export function renderRestart(view) {
  return panelSection(view, "/api/status", ["50%", "80%"], (box, s, reload) => {
    const line = el("div", { class: "test-result" });
    const say = (text) => showOutcome(line, null, text);
    const ask = el("button", { class: "btn small" }, "↻ restart server");
    const cancel = el("button", { class: "btn small ghost", hidden: true }, "cancel");
    const withdraw = el("button", { class: "btn small ghost", hidden: true }, "withdraw request");

    async function watch() {
      ask.disabled = true;
      withdraw.hidden = false;
      const ended = await watchRestart(box, s.started, (text, { withdrawable }) => {
        withdraw.hidden = !withdrawable;
        say(text);
      });
      if (ended === "gone") return;
      if (ended === "restarted") {
        toast("server restarted — running the committed code");
        reload();
        return;
      }
      if (ended === "withdrawn") say("request withdrawn — no restart");
      else showOutcome(line, false, "✗ not back after 3 minutes — check the supervisor (docker logs / systemctl status)");
      ask.disabled = false;
      withdraw.hidden = true;
    }

    let armed = false;
    function arm(on) {
      armed = on;
      cancel.hidden = !on;
      ask.textContent = on ? "confirm restart" : "↻ restart server";
      ask.classList.toggle("danger", on);
      ask.classList.toggle("armed", on);
      say(on ? "drains active runs, then the console goes down for a few seconds" : "");
    }
    cancel.onclick = () => arm(false);
    ask.onclick = async () => {
      if (!armed) { arm(true); return; }
      arm(false);
      ask.disabled = true;
      try {
        const r = await api("/api/settings/restart", { method: "POST" });
        say(r.parked
          ? "⟳ requested — a run is parked waiting on you (see Decisions); the drain starts once nothing is parked"
          : "⟳ requested…");
        watch();
      } catch (err) { toastError(err, 5000); ask.disabled = false; }
    };
    withdraw.onclick = () => act(withdraw, () => api("/api/settings/restart", { method: "DELETE" }),
      "restart request withdrawn");

    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:6px" },
        "Restart the daemon to load committed code — the same graceful path the self-audit ",
        "routine uses: nothing new fires, active runs finish (a run parked on a question defers ",
        "the drain), then the process exits and its supervisor relaunches it. The console drops ",
        "out for a few seconds."),
      el("div", { class: "row", style: "margin:6px 0" },
        el("span", { class: "small mono muted" }, `v${s.version} · process up since `),
        s.started ? when(s.started) : el("span", { class: "muted small" }, "(unknown)"),
        ask, cancel, withdraw),
      line);
    if (s.restart_requested) {
      say("⟳ a restart is already requested…");
      watch();
    }
  });
}

/** Follow a requested restart: `"restarted"` once a process with another start time answers,
 *  `"withdrawn"` once the request is gone from the same process, `"timeout"`, or `"gone"` with the
 *  page. `say(text, { withdrawable })` gets every step on the way. */
async function watchRestart(node, started, say) {
  let outcome;
  const ended = await pollUntil(node, async () => {
    let st;
    try { st = await api("/api/status"); }
    catch {
      say("⟳ server is down — waiting for the supervisor to relaunch it…", { withdrawable: false });
      return false;
    }
    if (st.started && st.started !== started) { outcome = "restarted"; return true; }
    if (!st.restart_requested) { outcome = "withdrawn"; return true; }
    const n = Object.keys(st.active_runs || {}).length;
    say(st.draining ? `⟳ draining — ${plural(n, "active run")} still finishing…`
      : n ? `⟳ requested — ${plural(n, "run")} active (a parked run defers the drain)…`
        : "⟳ requested — restarting momentarily…", { withdrawable: true });
    return false;
  }, { everyMs: POLL_MS, forMs: WATCH_FOR_MS });
  return ended === "done" ? outcome : ended;
}
