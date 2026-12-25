// Settings → Source repository: the scheduler's own code repo, and the remote its self-audit routine
// pushes to. The test asks the remote before anything is saved, so a private repo nobody signed in
// to is found here and not at the next push.

import { api } from "/static/data/api.js";
import { panelSection, runCheck, showOutcome } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

export function renderSource(view) {
  return panelSection(view, "/api/settings/source", ["60%", "90%"], (box, src) => {
    const input = el("input", { type: "text", value: src.remote || "",
      placeholder: "https://github.com/<you>/routine-scheduler.git — empty = local only" });
    const line = el("span", { class: "small mono" });
    const test = el("button", { class: "btn small" }, "test");
    test.onclick = () => {
      const remote = input.value.trim();
      if (!remote) { showOutcome(line, null, "enter a URL first"); return; }
      runCheck(test, line, "testing…", async () => {
        const r = await api("/api/settings/test-remote", { method: "POST", body: { remote } });
        return { ok: r.ok, text: r.ok ? `✓ ${r.detail || "reachable"}` : `✗ ${r.error}`,
          title: r.detail || "" };   // git's own words
      });
    };
    const save = el("button", { class: "btn small primary" }, "save + push");
    save.onclick = () => act(save, async () => {
      const r = await api("/api/settings/source", { method: "PUT", body: { remote: input.value.trim() } });
      toast(r.pushed ? "source: saved + pushed"
        : r.push_error ? `source: saved (push failed: ${r.push_error})` : "source: saved");
    });
    box.replaceChildren(
      el("div", { class: "muted small", style: "margin-bottom:6px" },
        "The scheduler's own code repo — where the self-audit routine commits and pushes its changes. ",
        "Set the remote to the fork those autonomous pushes should target."),
      el("div", { class: "row", style: "margin:9px 0" },
        el("span", { class: "ref-tag", style: "min-width:90px;text-align:center" }, src.branch),
        input, test, save),
      el("div", { style: "margin:-4px 0 8px 98px" }, line),
      el("div", { class: "faint small" }, src.home + (src.exists ? "" : "  ⚠ not a git repo")));
  });
}
