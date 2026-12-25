// The new-conversation form: an optional playbook, the first message, and the settings the first reply
// starts with. A playbook is the brief, and then the message only specialises it and may stay empty.

import { filePicker } from "/static/components/files/file-picker.js";
import { api, apiUpload } from "/static/data/api.js";
import { forgetField } from "/static/lib/formpersist.js";
import { navigate } from "/static/lib/router.js";
import { el, toast, toastError } from "/static/lib/util.js";
import { adminToggle } from "/static/views/conversations/admin-toggle.js";
import { newConversationSettings } from "/static/views/conversations/new-settings.js";
import { playbookPicker } from "/static/views/conversations/playbook-picker.js";
import { playbookSetup } from "/static/views/conversations/playbook-setup.js";

const TASK_PLACEHOLDER =
  "What should the agent do? The first message becomes the conversation's task…";
const PLAYBOOK_PLACEHOLDER =
  "Optional — anything specific for this run? The playbook is the brief…";

// Crosses one in-page navigation and no reload, so it is a module's own state, not storage.
let prefill = "";
/** The first message of the next form to mount: how a forked topic carries the person's text over. */
export function prefillNewConversation(text) { prefill = text || ""; }

/** Mount the form into `main`. */
export function mountNewConversation(main) {
  const text = el("textarea", { rows: 5, placeholder: TASK_PLACEHOLDER });
  if (prefill) { text.value = prefill; prefill = ""; }

  const setup = playbookSetup();
  let playbooks = [];
  const picker = playbookPicker(() => {
    text.placeholder = picker.value ? PLAYBOOK_PLACEHOLDER : TASK_PLACEHOLDER;
    setup.render(playbooks.find((p) => p.slug === picker.value)?.setup);
  });
  api("/api/playbooks").then((r) => {
    playbooks = r.playbooks || [];
    picker.render(playbooks);
  }).catch(() => { /* no list; a conversation without a playbook still starts */ });

  const settings = newConversationSettings();
  const attachments = filePicker();
  attachments.wirePaste(text);
  const admin = adminToggle({
    title: "start this conversation with the full toolset — sends the admin token on create",
    prompt: "Admin token — lifts capability gating for this conversation, starting with the first "
      + "reply. Stored for this browser session only; the server re-checks it on every request.",
    onMsg: "admin on — this conversation starts with the full toolset",
    offMsg: "admin off — the conversation starts normally",
  });

  const start = el("button", { class: "btn primary" }, "start conversation");
  start.onclick = async () => {
    if (!text.value.trim() && !picker.value) {
      toast("write the first message or pick a playbook");
      return;
    }
    if (setup.pending) { setup.demand(); return; }   // an unread proposal is never dropped silently
    start.disabled = true;
    try {
      const form = new FormData();
      form.append("text", text.value);
      if (picker.value) form.append("playbook", picker.value);
      settings.append(form, setup.value());
      for (const f of attachments.files()) form.append("files", f);
      const created = await apiUpload("/api/conversations", form, admin.headers());
      forgetField(text);
      settings.forgetDrafts();
      attachments.clearFiles();
      navigate(`#/conversations/${created.slug}`);
    } catch (err) { toastError(err, 5000); start.disabled = false; }
  };

  main.replaceChildren(
    el("div", { class: "page-head" }, el("div", {}, el("h1", {}, "New conversation"))),
    el("div", { class: "panel conv-new" },
      picker.node, setup.node, text,
      el("div", { class: "row mt", style: "gap:8px;flex-wrap:wrap" },
        attachments.picker, admin.node, start)),
    settings.node);
  text.focus();
}
