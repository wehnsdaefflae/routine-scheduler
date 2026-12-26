// Settings → GitHub: connecting the scheduler's git through GitHub's device flow, which needs no
// terminal — the operator enters a code on github.com while this page waits for it. The flow's id
// is in the URL (`?flow=`), so a reload picks the same code up again.

import { api } from "/static/data/api.js";
import { pollUntil } from "/static/lib/poll.js";
import { setQuery } from "/static/lib/router.js";
import { copyButton } from "/static/components/ui/copy-button.js";
import { panelSection, showOutcome } from "/static/views/settings/panel.js";
import { el, toast, toastError } from "/static/lib/util.js";

export function renderGithub(view, query) {
  return panelSection(view, "/api/settings/github", ["50%", "80%"], (box, g, reload) => {
    if (!g.gh) {
      box.replaceChildren(el("div", { class: "muted" }, g.error || "gh CLI not available"));
      return;
    }
    const status = el("span", { class: "small mono" });
    showOutcome(status, g.connected || null, g.connected ? `✓ connected as ${g.login}` : "not connected");
    const connect = el("button", { class: "btn small primary" }, g.connected ? "reconnect" : "connect GitHub");
    const flowArea = el("div", { class: "mt" });
    const follow = async (flow) => {
      connect.disabled = true;
      const login = await followFlow(flowArea, flow);
      // gone: the URL is another page's by now
      if (!box.isConnected) return;
      connect.disabled = false;
      setQuery({ flow: "" });
      if (login) { toast(`GitHub connected as ${login}`); reload(); }
    };
    connect.onclick = async () => {
      connect.disabled = true;
      flowArea.replaceChildren();
      let flow;
      try { flow = await api("/api/settings/github/device-start", { method: "POST" }); }
      catch (err) { toastError(err, 6000); connect.disabled = false; return; }
      if (!box.isConnected) return;
      setQuery({ section: "github", flow: flow.flow_id });
      follow(flow);
    };
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:6px" },
        "Authorize GitHub so the scheduler can clone / pull / push your (private) library + source ",
        "repos. You enter a code on github.com in your own browser — no terminal needed."),
      el("div", { class: "row", style: "margin:6px 0" }, status, connect), flowArea);

    if (query.flow && !g.connected) {
      api(`/api/settings/github/device-flow/${encodeURIComponent(query.flow)}`)
        .then((flow) => { if (box.isConnected) follow(flow); })
        // expired: the connect button is all there is left to show
        .catch(() => { if (box.isConnected) setQuery({ flow: "" }); });
    }
  });
}

/** Show the flow's code in `area` and wait for the operator to enter it. Resolves the login it
 *  connected, or null once `area` says why it did not. */
async function followFlow(area, flow) {
  const wait = el("div", { class: "muted mt" }, "waiting for you to authorize…");
  area.replaceChildren(el("div", { class: "panel warn" },
    el("div", {}, "1. Open ",
      el("a", { href: flow.verification_uri, target: "_blank", rel: "noopener" }, flow.verification_uri)),
    el("div", { class: "mt" }, "2. Enter code: ",
      el("code", { style: "font-size:18px;letter-spacing:2px;user-select:all" }, flow.user_code),
      copyButton(flow.user_code, "code copied")),
    wait));
  let answer = null;
  try {
    const ended = await pollUntil(area, async () => {
      answer = await api("/api/settings/github/device-poll", { method: "POST", body: { flow_id: flow.flow_id } });
      return answer.status === "connected" || answer.status === "error";
    }, { everyMs: (flow.interval || 5) * 1000, forMs: (flow.expires_in || 900) * 1000 });
    if (ended === "timeout") showOutcome(wait, false, "code expired — try again");
    else if (answer?.status === "error") showOutcome(wait, false, `✗ ${answer.error}`);
    else if (ended === "done") return answer.login;
  } catch (err) { showOutcome(wait, false, `✗ ${err.message}`); }
  return null;
}
