// The by-hand form of a machine, for adding one or editing a row. A save replaces the machine's
// WHOLE spec, so the form carries every field of it: one left out would be cleared by every edit.

import { api } from "/static/data/api.js";
import { runCheck, savedToast } from "/static/views/settings/panel.js";
import { act, el, toast } from "/static/lib/util.js";

const DEFAULT_PORT = 22;
const text = (placeholder, width) => el("input", { type: "text", placeholder, style: `width:${width}` });

/** `{ node, fill(machine) }`: the folded form, and the way a row opens it on itself. */
export function machineForm(reload) {
  const inputs = {
    name: text("name (gpu-box)", "130px"), host: text("host / IP", "150px"),
    user: text("ssh user", "110px"), key_var: text("KEY_VAR (Secrets)", "170px"),
    workdir: text("workdir (optional)", "170px"),
    share: text("share to mount, e.g. /srv/shared (optional)", "260px"),
    description: text("one-line description", "280px"), tags: text("tags, comma-separated", "200px"),
    host_key: el("textarea", { class: "code", rows: "2", style: "width:100%",
      placeholder: "click “scan host key” below to fill this — or paste ssh-keyscan output" }),
  };
  const portIn = el("input", { type: "number", style: "width:70px" });
  const exclusiveIn = el("input", { type: "checkbox", "data-mach-exclusive": "" });
  const typed = (key) => inputs[key].value.trim();
  const port = () => parseInt(portIn.value, 10) || DEFAULT_PORT;

  function show(m = {}) {
    for (const [key, input] of Object.entries(inputs)) {
      input.value = key === "tags" ? (m.tags || []).join(", ") : m[key] || "";
    }
    portIn.value = String(m.port ?? DEFAULT_PORT);
    exclusiveIn.checked = Boolean(m.exclusive);
  }
  show();

  const scanLine = el("span", { class: "small mono" });
  const scan = el("button", { class: "btn small" }, "scan host key");
  scan.onclick = () => {
    if (!typed("host")) { toast("enter the host first"); return; }
    runCheck(scan, scanLine, "scanning…", async () => {
      const r = await api("/api/settings/machines/scan", { method: "POST",
        body: { host: typed("host"), port: port() } });
      if (r.ok) inputs.host_key.value = r.host_key;
      return { ok: r.ok, text: r.ok ? "✓ scanned — review & save" : `✗ ${r.error}` };
    });
  };

  const save = el("button", { class: "btn primary" }, "save machine");
  save.onclick = () => act(save, async () => {
    const spec = Object.fromEntries(Object.keys(inputs).map((key) => [key, typed(key)]));
    if (!spec.name || !spec.host || !spec.user) { toast("name, host and user are required"); return; }
    const body = { ...spec, port: port(), exclusive: exclusiveIn.checked,
      tags: spec.tags.split(",").map((t) => t.trim()).filter(Boolean) };
    savedToast(await api(`/api/settings/machines/${encodeURIComponent(spec.name)}`,
      { method: "PUT", body }), `machine ${spec.name} saved`);
    show();
    await reload();
  });

  const row = (...nodes) => el("div", { class: "row mt", style: "flex-wrap:wrap;gap:6px" }, ...nodes);
  const node = el("details", { class: "panel mt", "data-add": "machine" },
    el("summary", {}, "add or edit by hand"),
    row(inputs.name, inputs.host, inputs.user, portIn),
    row(inputs.key_var, inputs.workdir, inputs.tags),
    // two different keys meet in this form, so each says beside its field which one it is
    el("div", { class: "muted small", style: "margin-top:3px" },
      el("code", {}, "KEY_VAR"), " = the NAME of a ",
      el("a", { href: "#/settings?section=secrets" }, "Secret"),
      " holding the private SSH login key (e.g. ", el("code", {}, "GPU_BOX_KEY"),
      ") — how the scheduler proves it may log in. Create the secret first; the machine ",
      "stays “no key_var” until it names one."),
    row(inputs.share, el("span", { class: "muted small", style: "align-self:center" },
      "a share mounts at mnt/<name>/ for bound routines")),
    el("div", { class: "row mt" }, inputs.description),
    el("label", { class: "row mt", style: "gap:8px" }, exclusiveIn,
      el("span", { class: "small" }, "exclusive — one job at a time: ", el("code", {}, "remote submit"),
        " queues a job behind the ones already running instead of launching it (a GPU box)")),
    el("div", { class: "field mt" }, el("span", {}, "host key (pinned server identity)"), inputs.host_key),
    el("div", { class: "row mt" }, scan, scanLine,
      el("span", { class: "muted small", style: "align-self:center" },
        "the SERVER's identity key — click scan to read and pin it over the network; ",
        "you normally never type here. Your login key does NOT go in this box (see ",
        el("code", {}, "KEY_VAR"), " above).")),
    el("div", { class: "row mt" }, save));
  return { node, fill(m) { show(m); node.open = true; } };
}
