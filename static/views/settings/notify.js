// Settings → Notifications, both opt-in per browser: OS notifications while a console tab is open,
// and Web Push, which reaches this browser with the console closed.

import { api } from "/static/data/api.js";
import * as notify from "/static/data/notify.js";
import { newestRead } from "/static/lib/latest.js";
import { pushReconcile, pushStatus, pushSubscribe, pushUnsubscribe } from "/static/data/push.js";
import { act, el, toast } from "/static/lib/util.js";

export function renderNotifications(view) {
  view.append(el("div", { class: "panel" },
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "Both are OPT-IN and per browser. Tab-open notifications fire from this console while any ",
      "tab is open; Web Push reaches this browser even with the console closed — ",
      "nothing is sent until you enable it here."),
    tabNotifications(), webPush()));
}

function tabNotifications() {
  const box = el("input", { type: "checkbox", checked: notify.enabled(), disabled: !notify.supported() });
  box.onchange = async () => {
    const on = await notify.setEnabled(box.checked);
    box.checked = on;
    toast(on ? "tab-open notifications enabled"
      : Notification.permission === "denied"
        ? "the browser blocked notifications — allow them in the site settings"
        : "tab-open notifications off");
  };
  return el("label", { class: "row", style: "gap:8px" }, box,
    el("div", {},
      el("div", { class: "t-title" }, "OS notifications while a console tab is open"),
      el("div", { class: "muted small" }, notify.supported()
        ? "new decisions pop up in the system tray; clicking one opens the Decisions page"
        : "this browser has no Notification API")));
}

/** The Web Push row, which paints itself once the browser has said how it stands. */
function webPush() {
  const row = el("div", { class: "mt" }, el("span", { class: "muted small" }, "Web Push — checking…"));
  const reads = newestRead();
  async function repaint() {
    const isNewest = reads.begin();
    const nodes = await pushControls(repaint);
    if (isNewest()) row.replaceChildren(...nodes);
  }
  repaint();
  return row;
}

async function pushControls(repaint) {
  if (!window.isSecureContext) {
    return [el("div", { class: "muted small" },
      "Web Push needs a secure context — serve the console over HTTPS (or open it via localhost, ",
      "e.g. an SSH tunnel) to enable push with the browser closed.")];
  }
  const { supported, subscribed } = await pushStatus();
  if (!supported) return pushUnsupported();
  if (subscribed) await pushReconcile();
  const info = await api("/api/push").catch(() => null);
  const enable = el("button", { class: "btn small primary", hidden: subscribed }, "enable on this browser");
  const disable = el("button", { class: "btn small danger", hidden: !subscribed }, "disable on this browser");
  const test = el("button", { class: "btn small", hidden: !subscribed }, "send test");
  enable.onclick = () => act(enable, async () => { await pushSubscribe(); repaint(); },
    "subscribed — decisions push to this browser now");
  disable.onclick = () => act(disable, async () => { await pushUnsubscribe(); repaint(); },
    "push disabled on this browser");
  test.onclick = () => act(test, async () => {
    const r = await api("/api/push/test", { method: "POST" });
    toast(`test sent to ${r.sent} browser(s)`);
  });
  return [
    el("div", { class: "t-title" },
      `Web Push (works with the browser closed) — this browser: ${subscribed ? "subscribed" : "not subscribed"}`
      + (info ? ` · ${info.subscriptions} browser(s) total` : "")),
    el("div", { class: "muted small" },
      "one notification per new decision, sent by the server — subscribe each browser/device you want reached"),
    el("div", { class: "row mt" }, enable, disable, test)];
}

/** iOS offers Web Push only to a console installed to the Home Screen, so an iPhone is told how. */
function pushUnsupported() {
  const installed = window.matchMedia("(display-mode: standalone)").matches;
  const hint = !installed && /iP(hone|ad|od)/.test(navigator.userAgent)
    ? el("div", { class: "muted small mt" },
      "On iPhone/iPad: open this console in Safari, tap Share → “Add to Home Screen”, ",
      "then open it from the home-screen icon and enable Web Push here — iOS only delivers ",
      "push to an installed console.") : null;
  return [el("div", { class: "muted small" }, "this browser does not support Web Push"), hint].filter(Boolean);
}
