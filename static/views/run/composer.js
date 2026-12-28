// The run page's one message box. Where a message goes follows the run's state, never a choice: a live
// run takes it at its next turn, an ended one is continued by it, in place.

import { filePicker } from "/static/components/files/file-picker.js";
import { referChip } from "/static/components/ui/refer-chip.js";
import { apiUpload } from "/static/data/api.js";
import { forgetField } from "/static/lib/formpersist.js";
import { el, toast, toastError } from "/static/lib/util.js";

/**
 * `{ node, setRef, setEnded(ended), offerRecipe(), focusRecipe() }`. `offerRecipe` says the run is a
 * routine's, so that a message continuing it may be allowed to edit that routine's recipe;
 * `focusRecipe` ticks that and brings the box to the reader. `onContinued()` is called when a message
 * was accepted by an ended run, which is live again from then on; `onSent()` when a live run's was
 * filed.
 */
export function createRunComposer(runId, { onContinued, onSent }) {
  // An explicit draft key: the placeholder, the default one, changes with the run's state.
  const input = el("textarea", { rows: 2, placeholder: "message…", "data-persist": "run-msg" });
  const sendBtn = el("button", { class: "btn primary" }, "send");
  const { picker, files, clearFiles, wirePaste } = filePicker();
  wirePaste(input);
  const ref = referChip(input, { className: "composer-ref mt" });
  const recipe = el("input", { type: "checkbox", "data-nopersist": true });
  const recipeLabel = el("label", { class: "row small", hidden: true,
    style: "gap:4px;align-items:center;white-space:nowrap;color:var(--ink-2)",
    title: "when checked, the continued conversation may edit this routine's recipe files "
      + "(main.md, stages/, tuning.yaml) — it still sees this whole conversation" },
    recipe, el("span", {}, "editable recipe"));
  let ended = false, recipeOffered = false;

  function sync() {
    recipeLabel.hidden = !(ended && recipeOffered);
    if (recipeLabel.hidden) recipe.checked = false;
    if (recipe.checked) {
      input.placeholder = "message… (this continuation may edit the routine's recipe files)";
    } else {
      input.placeholder = ended ? "message… (continues this run)" : "inject a message into the run…";
    }
  }
  recipe.onchange = sync;
  sync();

  /** Empty the box and its stored draft: what the server has must not refill it on reload. */
  function clear() {
    input.value = "";
    clearFiles();
    forgetField(input);
  }

  async function continueRun(form) {
    if (recipe.checked) form.append("recipe_edit", "1");
    await apiUpload(`/api/runs/${runId}/converse`, form);
    clear();
    toast(recipe.checked
      ? "message delivered — the conversation continues with an editable recipe…"
      : "message delivered — waking the run to continue the conversation…");
    onContinued();
  }

  async function inject(form) {
    const r = await apiUpload(`/api/runs/${runId}/inject`, form);
    toast(r.delivery === "mid-run" ? "injected — picked up at the next turn" : "queued for the next run");
    clear();
    ref.clear();
    onSent();
  }

  async function send() {
    // Ctrl+Enter reaches here past the disabled button, and the text stays until the send landed
    if (sendBtn.disabled || !input.value.trim()) return;
    sendBtn.disabled = true;
    const form = new FormData();
    form.append("text", ref.pending
      ? `> re ${ref.pending.label}: ${ref.pending.snippet}\n\n${input.value}` : input.value);
    for (const f of files()) form.append("files", f);
    try {
      if (ended) {
        await continueRun(form);
        return;   // the page is about to remount on the live run: the button stays disabled
      }
      await inject(form);
    } catch (err) { toastError(err); }
    sendBtn.disabled = false;
  }
  sendBtn.onclick = send;
  input.onkeydown = (e) => {
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); send(); }
  };

  return {
    node: el("div", { class: "run-composer" }, ref.node,
      el("div", { class: "row composer" }, input, sendBtn, picker, recipeLabel)),
    setRef: ref.setRef,
    setEnded(now) { ended = now; sync(); },
    offerRecipe() { recipeOffered = true; sync(); },
    focusRecipe() {
      recipe.checked = true;
      sync();
      input.scrollIntoView({ block: "center" });
      input.focus();
    },
  };
}
