// The one message box of a routine's page: what is typed or attached here is queued in the inbox
// for the next run — or, through the page's Run now, becomes that run's brief. So the text and the
// picked files are readable from outside.

import { apiUpload } from "/static/data/api.js";
import { filePicker } from "/static/components/files/file-picker.js";
import { forgetField } from "/static/lib/formpersist.js";
import { el, toast, toastError } from "/static/lib/util.js";

const MAX_HEIGHT_PX = 480;

/** messageComposer(slug, { actions, onQueued }) → { node, text, files, clearText, clearFiles }.
 *  `actions` are buttons beside the send button; `onQueued` runs once a message is in the inbox.
 *  A file without words is a message in its own right. */
export function messageComposer(slug, { actions = [], onQueued }) {
  const box = el("textarea", { rows: 3, "data-persist": `nextrun-msg-${slug}`,
    placeholder: "Tell the next run something — a priority, a correction, something to do "
      + "or check" });
  box.addEventListener("input", () => {      // grows with what is typed
    box.style.height = "auto";
    box.style.height = `${Math.min(box.scrollHeight + 2, MAX_HEIGHT_PX)}px`;
  });
  const { picker, files, clearFiles, wirePaste } = filePicker();
  wirePaste(box);
  const clearText = () => { box.value = ""; forgetField(box); };
  const send = el("button", { class: "btn primary", onclick: queue }, "Queue for next run");

  async function queue() {
    const text = box.value;
    const picked = files();
    if (!text.trim() && !picked.length) return;
    send.disabled = true;
    clearText();
    try {
      const fd = new FormData();
      fd.append("text", text);
      for (const f of picked) fd.append("files", f);
      const r = await apiUpload(`/api/routines/${slug}/messages`, fd);
      clearFiles();
      toast(r.delivery === "mid-run"
        ? "queued — the RUNNING run picks it up at its next turn"
        : "queued — the next run reads it at boot");
      await onQueued?.();
    } catch (err) { box.value = text; toastError(err); }
    finally { send.disabled = false; }
  }

  return {
    node: el("div", { class: "msg-composer" },
      box, el("div", { class: "row mt" }, picker, el("span", { style: "flex:1" }), send, ...actions)),
    text: () => box.value, files, clearText, clearFiles,
  };
}
