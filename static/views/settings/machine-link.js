// Settings → Virtual machine: where the machine's own pages are. They hold its settings, beside what the
// settings do.

import { el } from "/static/lib/util.js";

export function renderMachineLink(view) {
  view.append(el("div", { class: "panel" },
    el("div", { class: "muted small" }, "The one machine on this server in which routines can run their "
      + "commands and have a screen."),
    el("div", { class: "row mt" },
      el("a", { class: "btn small", href: "#/machine" }, "state, screens and limits"),
      el("a", { class: "btn small", href: "#/machine/network" }, "what it may reach"))));
}
