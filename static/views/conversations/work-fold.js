// The tool work between two messages of a chat, folded into one expandable group: its summary line
// says what is being done, its body is the shared transcript at full altitude.

import { createTranscript } from "/static/components/transcript/transcript.js";
import { mdInline } from "/static/components/ui/prose.js";
import { plural } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";

const SAY_CHARS = 110;      // of a step's narration, on the summary line
const CLOSING_BRIEFS = 3;   // how many of its last steps a closed fold names

/** The folds of one chat, appended to `root` as work happens; at most one is open.
 *  `transcriptOpts` are the shared transcript's own options. */
export function workFolds(root, transcriptOpts) {
  let open = null;          // { summary, transcript, briefs }

  function ensure() {
    if (open) return open;
    const summary = el("summary", {}, "⚙ working…");
    const body = el("div", { class: "fold-body" });
    const transcript = createTranscript(body, transcriptOpts);
    root.append(el("details", { class: "work-fold" }, summary, body));
    open = { summary, transcript, briefs: [] };
    return open;
  }

  return {
    /** An action: one more step, named on the summary line. */
    step(ev) {
      const p = ev.payload || {};
      const { summary, transcript, briefs } = ensure();
      briefs.push(p.kind === "util" ? (p.name || "util") : p.kind);
      summary.replaceChildren(`⚙ working — ${plural(briefs.length, "step")}${p.say ? " · " : ""}`,
        p.say ? mdInline(String(p.say).slice(0, SAY_CHARS)) : "");
      transcript.add(ev);
    },
    /** Trace detail, opening a fold when none is. */
    add(ev) { ensure().transcript.add(ev); },
    /** Detail of a step already shown; without an open fold it belongs to nothing here. */
    addIfOpen(ev) { open?.transcript.add(ev); },
    close(status = "ok") {
      if (!open) return;
      const { summary, briefs } = open;
      const last = briefs.slice(-CLOSING_BRIEFS).join(" · ");
      summary.replaceChildren(`${status === "failed" ? "✕" : "⚙"} ${plural(briefs.length, "step")}`
        + (last ? ` — ${last}` : ""));
      open = null;
    },
  };
}
