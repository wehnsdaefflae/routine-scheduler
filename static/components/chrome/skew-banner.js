// The banner that says this page is newer than the server. `/static` is served live from disk while
// every Python object stays at the build the process booted with, and that old server drops a form
// field it does not know without a word. The server holds both stamps and publishes the verdict on
// /api/status (`build_skew`, `disk_build`).
//
// The remedy is a restart: the stale half is the process, and a reload fetches the files the browser
// already has. Reload is offered second, for the opposite skew. The banner cannot be dismissed — a
// console that discards what is typed must go on saying so.

import { api } from "/static/data/api.js";
import { el, toast, toastError } from "/static/lib/util.js";

/** What stands between the request and the exit: the daemon leaves at its first quiet moment, which
 *  on a busy instance is a long wait, and saying so tells a slow button from a dead one. */
function requestedNote({ active_runs: active, parked }) {
  if (!active) return " — restarting momentarily; the console will come back on its own.";
  return ` — queued behind ${active} active run(s)${parked ? ", one parked on you" : ""};`
    + " it restarts at the first quiet moment, then this banner clears.";
}

/** The restart button and the note beside it. Once asked for, the button stays disabled: a second
 *  request would do nothing. */
function restartControl(alreadyRequested) {
  const note = el("span", { class: "small muted" }, alreadyRequested
    ? " — waiting for a quiet moment; the console goes down for a few seconds, then comes back."
    : "");
  const button = el("button", { class: "btn small primary", disabled: alreadyRequested,
    onclick: async () => {
      button.disabled = true;
      try {
        const res = await api("/api/settings/restart", { method: "POST" });
        button.textContent = "restart requested";
        note.textContent = requestedNote(res);
        toast("restart requested");
      } catch (err) {
        button.disabled = false;
        toastError(err, 5000);
      }
    } }, alreadyRequested ? "restart already requested" : "restart the server");
  return { button, note };
}

/** Show, or clear, the banner for one /api/status payload. */
export function renderSkewBanner(s) {
  const banner = document.getElementById("skew-banner");
  if (!banner) return;
  if (!s?.build_skew) { banner.hidden = true; banner.replaceChildren(); return; }
  const { button, note } = restartControl(Boolean(s.restart_requested));
  banner.replaceChildren(
    el("span", { class: "nb-text" },
      el("b", {}, "This page is newer than the server. "),
      `The console's files are at ${s.disk_build || "a newer build"}, the running server at `,
      `${s.build || "an older one"}. Until the SERVER restarts, a form may send fields it does `,
      "not know — and it drops them without saying so. Reloading cannot fix this one: the files "
      + "are already current, the process is not."),
    button,
    el("button", { class: "btn small", onclick: () => location.reload() }, "reload the page"),
    note);
  banner.hidden = false;
}
