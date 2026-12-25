// The message composer of an open conversation: the box with its attachments, reference chip and slash
// commands, and the controls beside it — admin, background, send, stop, save as playbook. It sends;
// what a sent message does to the page is the thread's (`onSent`).

import { filePicker } from "/static/components/files/file-picker.js";
import { referChip } from "/static/components/ui/refer-chip.js";
import { api, apiUpload } from "/static/data/api.js";
import { forgetField } from "/static/lib/formpersist.js";
import { el, toast, toastError } from "/static/lib/util.js";
import { adminToggle } from "/static/views/conversations/admin-toggle.js";
import { backgroundButton } from "/static/views/conversations/bg-start.js";
import { playbookRow } from "/static/views/conversations/playbook-row.js";
import { slashCommands } from "/static/views/conversations/slash-commands.js";

/** Ends a live reply at its next turn boundary. A conversation's budgets default to unlimited, so the
 *  person must always be able to stop it. */
function stopButton(runId) {
  const btn = el("button", { class: "btn small danger", hidden: true,
    title: "stop this reply now — it aborts at the next turn boundary" }, "✕ stop");
  btn.onclick = async () => {
    btn.disabled = true;
    try { await api(`/api/runs/${runId}/abort`, { method: "POST" }); toast("stopping the reply…"); }
    catch (err) { toastError(err); btn.disabled = false; }
  };
  return btn;
}

const sentToast = (sent) => {
  if (sent.command) return "command running — you keep the turn";
  return sent.delivery === "mid-run" ? "delivered — picked up next turn" : "waking the conversation…";
};

/** `{ node, setRef, setLive }` for the conversation in `detail`. `onSent(response, text)` is called with
 *  the server's answer and the text as sent, `onBackgroundStarted()` once a detached task was filed. */
export function createComposer({ slug, detail, onSent, onBackgroundStarted }) {
  const input = el("textarea", { rows: 2, placeholder: "message…  (Ctrl+Enter sends · / for commands)" });
  const { picker, files, clearFiles, wirePaste } = filePicker();
  wirePaste(input);
  const ref = referChip(input);
  const commands = slashCommands(slug, input);
  const admin = adminToggle({
    title: "run this conversation with the full toolset — sends the admin token with each message",
    prompt: "Admin token — lifts capability gating for this conversation. Stored for this browser "
      + "session only; the server re-checks it on every message.",
    onMsg: "admin on — this conversation runs with the full toolset",
    offMsg: "admin off — messages send normally",
  });
  // The stored draft goes with the text: what the server has must not refill the box on reload.
  const clearText = () => { input.value = ""; forgetField(input); };
  const background = backgroundButton({ slug, text: () => input.value, clear: clearText,
                                        onStarted: onBackgroundStarted });
  const send = el("button", { class: "btn primary" }, "send");
  const stop = stopButton(detail.run_id);

  async function submit() {
    // Ctrl+Enter reaches here past the disabled button, and the text stays until the send landed
    if (send.disabled || !input.value.trim()) return;
    send.disabled = true;
    try {
      const isCommand = await commands.isCommand(input.value);
      // a reference leads the text as one quoted line; a command must keep its /<kind> head
      const text = ref.pending && !isCommand
        ? `> re ${ref.pending.label}: ${ref.pending.snippet}\n\n${input.value}` : input.value;
      const form = new FormData();
      form.append("text", text);
      if (isCommand) form.append("command", "1");
      for (const f of files()) form.append("files", f);
      const sent = await apiUpload(`/api/conversations/${slug}/message`, form, admin.headers());
      ref.clear();
      clearText();
      clearFiles();
      toast(sentToast(sent));
      onSent(sent, text);
    } catch (err) { toastError(err, 5000); }
    send.disabled = false;
  }
  send.onclick = submit;
  input.onkeydown = (e) => {
    if (commands.onKey(e)) return;
    if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); submit(); }
  };

  return {
    node: el("div", { class: "conv-composer" }, commands.helpPanel, ref.node,
      el("div", { class: "cmd-anchor" }, commands.suggests, input),
      el("div", { class: "row", style: "gap:8px" },
        picker, commands.helpBtn, admin.node, background, send, stop),
      playbookRow(slug, detail)),
    setRef: ref.setRef,
    setLive(live) { stop.hidden = !live; if (live) stop.disabled = false; },
  };
}
