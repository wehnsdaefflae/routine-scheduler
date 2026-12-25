// The lane editors (docs/lanes-tags.md): one creates a lane, one changes it. A lane decides WHEN its
// members fire and in what ORDER, nothing else; what a member may do and reach is its own config,
// edited on its own page, so deleting a lane only gives its members back their own schedules.
//
// They are dialogs because the page redraws its list on every bus event, under whatever is being typed.

import { scheduleEditor } from "/static/components/settings/schedule.js";
import { confirmDialog, openModal } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";
import { plural } from "/static/lib/format.js";
import { el, toast, toastError } from "/static/lib/util.js";

/** The routines a lane may take, and how many it may not: a routine is in at most ONE lane, so one
 *  that another holds is not offered. `own` is the lane being edited. */
function membersFor(data, own = "") {
  const claimed = new Set((data.lanes || []).filter((lane) => lane.id !== own)
    .flatMap((lane) => (lane.members || []).map((m) => m.slug)));
  return { free: data.known_routines.filter((r) => !claimed.has(r.slug)), claimed: claimed.size };
}

/** A dialog titled `title` around `body`; returns its close(), which calls `onClose` once. A click on
 *  the scrim does not close it: half-made changes would go with it. */
function dialog(title, body, { onClose } = {}) {
  const heading = el("strong", {}, title);
  let open = true;
  const close = () => {
    if (!open) return;
    open = false;
    unmount();
    onClose?.();
  };
  const closeBtn = el("button", { class: "btn small ghost", "data-lane-editor-close": "",
    onclick: close }, "✕ close");
  const unmount = openModal(el("div", { class: "panel",
    style: "min-width:min(560px,92vw);max-width:92vw;max-height:88vh;overflow:auto" },
  el("div", { class: "row", style: "justify-content:space-between;align-items:center" },
    heading, closeBtn), body),
  { label: heading, focus: closeBtn, onCancel: close, scrimCancels: false });
  return close;
}

/** What a chain does when a member fails; "" inherits the instance's default. */
function onFailureSelect(data, current = "") {
  const select = el("select", { "data-lane-onfailure": "" },
    el("option", { value: "" }, "inherit default"),
    data.on_failure_vocab.map((v) => el("option", { value: v }, v)));
  select.value = current || "";
  return select;
}

const field = (label, control) =>
  el("label", { class: "small" }, el("div", { class: "muted" }, label), control);

/** Create a lane: its name, its members and what a failure does. Order and schedule are the editor's. */
export function openLaneCreate(data, { reload }) {
  const { free, claimed } = membersFor(data);
  const name = el("input", { type: "text", placeholder: "lane name",
    "data-lane-new-name": "", "data-nopersist": true, style: "width:220px" });
  const members = el("select", { multiple: true, size: "6", style: "min-width:240px",
    "data-lane-members": "" }, free.map((r) => el("option", { value: r.slug }, r.name)));
  const onFailure = onFailureSelect(data);
  const add = el("button", { class: "btn primary" }, "add lane");
  const close = dialog("New lane", el("div", { class: "mt" },
    el("div", { class: "muted small", style: "margin-bottom:8px" },
      "A lane runs its routines in order, one after another — it is the only thing that "
      + "decides when they fire. For a flow with an inbound and an outbound end, bracket the "
      + "lane: an inbound-router routine first, an outbound-sender routine last. Fire order "
      + "and the lane schedule are edited on the lane after it is created."),
    el("div", { class: "row", style: "flex-wrap:wrap;gap:10px;align-items:flex-start" },
      field("name", name), field("members (Ctrl/⌘-click to multi-select)", members),
      field("on failure", onFailure)),
    claimed ? el("div", { class: "muted small mt" },
      `${plural(claimed, "routine is", "routines are")} not listed — each already `
      + "runs in another lane; a routine belongs to at most one") : null,
    el("div", { class: "row mt" }, add)));
  name.focus();
  add.onclick = async () => {
    const wanted = name.value.trim();
    if (!wanted) { toast("a lane name is required"); return; }
    add.disabled = true;
    try {
      await api("/api/lanes", { method: "POST", body: { name: wanted,
        members: [...members.selectedOptions].map((o) => ({ slug: o.value })),
        on_failure: onFailure.value || null } });
      toast(`lane “${wanted}” added`);
      close();
      reload();
    } catch (err) { toastError(err); }
    add.disabled = false;
  };
}

/** A blank name cannot be saved, so it snaps back to the one the lane has. */
function nameField(lane, patch) {
  const input = el("input", { type: "text", value: lane.name, "data-lane-name": "",
    "data-nopersist": true, style: "width:220px", onchange: () => {
      const name = input.value.trim();
      if (name) patch({ name });
      else input.value = lane.name;
    } });
  return field("name", input);
}

/** The members in fire order, each movable and removable. `save(members)` sends a NEW list: the lane
 *  shown changes only with the server's reply. */
function memberRows(members, save) {
  const swapped = (a, b) => {
    const next = [...members];
    [next[a], next[b]] = [next[b], next[a]];
    return next;
  };
  return el("div", { class: "mt" },
    members.length ? null : el("div", { class: "muted small" }, "no members"),
    members.map((m, i) => el("div", { class: "row", style: "gap:6px;align-items:center",
                                      "data-member": m.slug },
      el("span", { class: "small mono", style: "width:22px" }, `${i + 1}.`),
      el("span", { class: "small", style: "min-width:160px" }, m.slug),
      el("button", { class: "btn small", disabled: i === 0,
        onclick: () => save(swapped(i - 1, i)) }, "↑"),
      el("button", { class: "btn small", disabled: i === members.length - 1,
        onclick: () => save(swapped(i, i + 1)) }, "↓"),
      el("button", { class: "btn small danger",
        onclick: () => save(members.filter((_, j) => j !== i)) }, "remove"))));
}

/** Adds a routine that is in no lane; null when there is none. */
function addMemberRow(lane, data, save) {
  const present = new Set(lane.members.map((m) => m.slug));
  const addable = membersFor(data, lane.id).free.filter((r) => !present.has(r.slug));
  if (!addable.length) return null;
  const select = el("select", { "data-lane-add-member": "" },
    addable.map((r) => el("option", { value: r.slug }, r.name)));
  return el("div", { class: "row mt", style: "gap:6px;align-items:center" }, select,
    el("button", { class: "btn small",
      onclick: () => save([...lane.members, { slug: select.value }]) }, "add member"));
}

function failureRow(lane, data, patch) {
  const select = onFailureSelect(data, lane.on_failure);
  select.onchange = () => patch({ on_failure: select.value || null, set_on_failure: true });
  return el("div", { class: "row mt", style: "gap:8px;align-items:center" },
    el("span", { class: "small" }, "on failure:"), select,
    el("span", { class: "muted small" }, `inherit = the instance default (${data.default_on_failure})`));
}

function scheduleRow(lane, data, patch) {
  const schedule = scheduleEditor(lane.schedule_friendly || { frequency: "manual" }, data.server_tz);
  return el("div", { class: "mt", "data-lane-schedule": "" },
    el("div", { class: "small", style: "font-weight:600" }, "Schedule"),
    el("div", { class: "muted small" },
      "fires the chain on this cadence — members run in order; each member's own "
      + "schedule is suppressed while this is set"),
    schedule.node,
    el("div", { class: "row mt" }, el("button", { class: "btn small", "data-lane-schedule-save": "",
      onclick: () => patch({ schedule: { friendly: schedule.value() } }) }, "save schedule")));
}

function deleteRow(lane, close) {
  const remove = async () => {
    if (!(await confirmDialog(`Delete lane “${lane.name}”? Its members go back to their own `
      + "schedules; nothing else about them changes.", { confirmLabel: "delete" }))) return;
    try {
      await api(`/api/lanes/${lane.id}`, { method: "DELETE" });
      toast("lane deleted");
      close();
    } catch (err) { toastError(err); }
  };
  return el("div", { class: "row mt", style: "justify-content:flex-end" },
    el("button", { class: "btn small danger", onclick: remove }, "delete lane"));
}

/** Edit a lane. Every control saves at once and the dialog is redrawn from the reply, so it shows what
 *  the store holds — after a refused save too. Closing it reloads the page. */
export function openLaneEditor(lane, data, { reload }) {
  let shown = lane;   // replaced by each reply, never edited: it is the page's own record
  const body = el("div", { class: "mt", "data-lane": lane.id });
  const close = dialog(`Lane “${lane.name}”`, body, { onClose: reload });

  // Inert until the reply is drawn: a second click would act on rows from before the first.
  async function patch(fields) {
    body.inert = true;
    try {
      shown = (await api(`/api/lanes/${lane.id}`, { method: "PATCH", body: fields })).lane;
    } catch (err) { toastError(err); }
    body.inert = false;
    draw();
  }

  function draw() {
    const current = { ...shown, members: shown.members || [] };
    const save = (members) => patch({ members });
    body.replaceChildren(...[
      nameField(current, patch),
      memberRows(current.members, save),
      addMemberRow(current, data, save),
      failureRow(current, data, patch),
      scheduleRow(current, data, patch),
      el("div", { class: "muted small mt", "data-lane-config-note": "" },
        "Permissions, rules, secrets, roots and shared stores are each member's own settings, "
        + "not the lane's — change them on the member's own page."),
      deleteRow(current, close)].filter(Boolean));
  }

  draw();
  body.querySelector("[data-lane-name]").focus();
}
