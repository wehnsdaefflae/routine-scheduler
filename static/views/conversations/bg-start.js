// "⇥ background": start a DETACHED TASK from the composer. The message box is the task's prompt and its
// first line is offered as the label. The conversation's own reply is NOT started: delegating a job is
// not asking the assistant something.

import { apiUpload } from "/static/data/api.js";
import { promptDialog } from "/static/components/ui/dialog.js";
import { el, toast, toastError } from "/static/lib/util.js";

//: the longest label offered; the person may type any other
const LABEL_MAX = 60;

/** The label offered for `text`: its first non-empty line, clipped. */
function labelFor(text) {
  const first = String(text || "").split("\n").map((l) => l.trim()).find(Boolean) || "";
  return first.length > LABEL_MAX ? `${first.slice(0, LABEL_MAX - 1)}…` : first;
}

/** The composer's background control. `text()` reads the composer, `clear()` empties it and its stored
 *  draft, `onStarted()` is called once the server has the task. */
export function backgroundButton({ slug, text, clear, onStarted }) {
  const btn = el("button", { class: "btn small",
    title: "start this as a DETACHED background task — it runs as its own process and hands "
      + "its result back here; no reply is started" }, "⇥ background");
  btn.onclick = async () => {
    const prompt = String(text() || "").trim();
    if (!prompt) { toast("type the task first — the message box is the task's prompt"); return; }
    const label = await promptDialog(
      "Start a detached background task. The message box is its prompt; this is the label the "
      + "rail shows it under.", { placeholder: "what this task is", value: labelFor(prompt) });
    if (label == null) return;                      // cancelled: the text stays in the box
    btn.disabled = true;
    try {
      const fd = new FormData();
      fd.append("prompt", prompt);
      fd.append("label", label || labelFor(prompt));
      const r = await apiUpload(`/api/conversations/${slug}/background`, fd);
      clear();
      toast(`background task started: ${r.taskid}`);
      onStarted();
    } catch (err) { toastError(err, 5000); }
    btn.disabled = false;
  };
  return btn;
}
