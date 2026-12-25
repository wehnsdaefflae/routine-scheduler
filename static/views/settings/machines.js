// Settings -> remote machines (SSH catalog) - split from settings/page.js (one section per module; settings/page.js keeps
// the section order, nav, and deep-link jump). Appends its own panel and returns the fill
// promise so settings/page.js can await all sections before the anchor jump.

import { api } from "/static/data/api.js";
import { confirmDialog } from "/static/components/ui/dialog.js";
import { act, el, toast } from "/static/lib/util.js";
import { panelSection, savedToast } from "/static/views/settings/common.js";
import { openMachineWizard } from "/static/views/settings/machine-wizard.js";

export function renderMachines(view) {
  // -- remote machines (SSH catalog) ----------------------------------------------
  return panelSection(view, "/api/settings/machines", ["60%", "85%"], (machBox, d, reload) => {
    machBox.replaceChildren(el("div", { class: "muted small", style: "margin-bottom:6px" },
      "SSH hosts a routine can act on (a GPU box, a build server). “Set up a machine” walks ",
      "through it: the scheduler pins the host key, creates the login key, puts it on the box ",
      "and tests the connection. Then bind the machine on a routine's page."));

    // The wizard is a dialog, one step at a time: for a new machine, or an existing row's key.
    const openWizard = (machine = null) => openMachineWizard({ machine, onDone: reload });
    const wizBtn = el("button", { class: "btn primary", "data-mach-wizard-open": "" }, "+ set up a machine");
    wizBtn.onclick = () => openWizard();

    // Existing machines — status + test/edit/delete.
    if (!d.machines.length)
      machBox.append(el("div", { class: "muted small", "data-mach-empty": "" }, "no machines yet"));
    else machBox.append(el("div", { class: "tablewrap" }, el("table", { class: "list stack" }, el("tbody", {},
      d.machines.map((m) => {
        const testOut = el("span", { class: "small mono" });
        const testBtn = el("button", { class: "btn small" }, "test");
        testBtn.onclick = async () => {
          testBtn.disabled = true; testOut.style.color = ""; testOut.textContent = "testing…";
          try {
            const r = await api(`/api/settings/machines/${encodeURIComponent(m.name)}/test`, { method: "POST" });
            testOut.style.color = r.ok ? "var(--ok)" : "var(--err)";
            testOut.textContent = r.ok ? "✓ reachable" : `✗ ${r.error}`;
            testOut.title = (r.warnings || []).join("; ");
            // the test also asks the box who its login is: a changed answer shows or hides
            // the row's root-command checkbox
            if (r.ok && r.privileged !== m.privileged) reload();
          } catch (err) { testOut.style.color = "var(--err)"; testOut.textContent = `✗ ${err.message}`; }
          testBtn.disabled = false;
        };
        const accessBtn = el("button", { class: "btn small", title: "create or reuse its login key and put it on the box" },
          "set up access");
        accessBtn.onclick = () => openWizard(m);
        const editBtn = el("button", { class: "btn small" }, "edit");
        editBtn.onclick = () => fillForm(m);
        const delBtn = el("button", { class: "btn small danger" }, "delete");
        delBtn.onclick = () => act(delBtn, async () => {
          if (!(await confirmDialog(`Delete machine ${m.name}?`, { confirmLabel: "delete" }))) return;
          savedToast(await api(`/api/settings/machines/${encodeURIComponent(m.name)}`,
                               { method: "DELETE" }), `machine ${m.name} deleted`);
          reload();
        });
        const flags = [
          m.has_host_key ? null : el("span", { class: "small", style: "color:var(--warn)" }, "no host key"),
          m.has_key ? null : el("span", { class: "small", style: "color:var(--warn)" },
            m.key_var ? `key ${m.key_var} unset` : "no key_var")].filter(Boolean);
        // Who the login is, as the box last said (a test asks it). Root — or never asked —
        // puts every run holding this machine under its routine's root command check.
        const rights = el("div", { class: "muted small", "data-mach-privilege":
            m.privileged === false ? "user" : m.privileged ? "root" : "unknown" },
          m.privileged === false ? `unprivileged login (${m.privilege_why})`
            : m.privileged ? `root login (${m.privilege_why}) · routines holding it check their commands`
              : "login rights not probed yet (test finds out) — treated as root");
        return el("tr", { "data-mach": m.name },
          el("td", {}, el("strong", {}, m.name),
            m.description ? el("div", { class: "muted small" }, m.description) : null,
            m.share ? el("div", { class: "muted small mono" }, `mnt/${m.name}/ ← ${m.share}`) : null,
            m.exclusive ? el("div", { class: "muted small" }, "exclusive · submitted jobs queue, one at a time") : null,
            rights),
          el("td", { class: "muted small mono" }, `${m.user}@${m.host}:${m.port}`),
          el("td", { class: "small" }, flags.length ? flags : el("span", { style: "color:var(--ok)" }, "✓ ready")),
          el("td", {}, el("div", { class: "row" }, testBtn, accessBtn, editBtn, delBtn), testOut));
      })))));

    // Add / edit form. PUT upserts by name; editing a row prefills it.
    const inp = (ph, w) => el("input", { type: "text", placeholder: ph, style: `width:${w}` });
    const nameIn = inp("name (gpu-box)", "130px"), hostIn = inp("host / IP", "150px");
    const userIn = inp("ssh user", "110px"), portIn = el("input", { type: "number", value: "22", style: "width:70px" });
    const keyVarIn = inp("KEY_VAR (Secrets)", "170px"), wdIn = inp("workdir (optional)", "170px");
    const shareIn = inp("share to mount, e.g. /srv/shared (optional)", "260px");
    const descIn = inp("one-line description", "280px"), tagsIn = inp("tags, comma-separated", "200px");
    const hkIn = el("textarea", { class: "code", rows: "2", style: "width:100%",
      placeholder: "click “scan host key” below to fill this — or paste ssh-keyscan output" });
    // `exclusive` is part of the machine's spec like every field above, and the PUT replaces
    // the whole spec: a form that does not carry it writes `false` over an exclusive box on
    // every edit, which is how editing a GPU box's description switched its queue off.
    const exclIn = el("input", { type: "checkbox", "data-mach-exclusive": "" });
    const scanOut = el("span", { class: "small mono" });
    const scanBtn = el("button", { class: "btn small" }, "scan host key");
    scanBtn.onclick = async () => {
      if (!hostIn.value.trim()) { toast("enter the host first"); return; }
      scanBtn.disabled = true; scanOut.style.color = ""; scanOut.textContent = "scanning…";
      try {
        const r = await api("/api/settings/machines/scan", { method: "POST",
          body: { host: hostIn.value.trim(), port: parseInt(portIn.value, 10) || 22 } });
        if (r.ok) { hkIn.value = r.host_key; scanOut.style.color = "var(--ok)"; scanOut.textContent = "✓ scanned — review & save"; }
        else { scanOut.style.color = "var(--err)"; scanOut.textContent = `✗ ${r.error}`; }
      } catch (err) { scanOut.style.color = "var(--err)"; scanOut.textContent = `✗ ${err.message}`; }
      scanBtn.disabled = false;
    };
    function fillForm(m) {
      nameIn.value = m.name; hostIn.value = m.host; userIn.value = m.user; portIn.value = m.port;
      keyVarIn.value = m.key_var || ""; wdIn.value = m.workdir || ""; descIn.value = m.description || "";
      shareIn.value = m.share || ""; tagsIn.value = (m.tags || []).join(", "); hkIn.value = m.host_key || "";
      exclIn.checked = !!m.exclusive;
      form.open = true;                 // "edit" opens the same form, prefilled
      machBox.scrollIntoView({ behavior: "smooth", block: "end" });
    }
    const saveBtn = el("button", { class: "btn primary" }, "save machine");
    saveBtn.onclick = () => act(saveBtn, async () => {
      const name = nameIn.value.trim();
      if (!name || !hostIn.value.trim() || !userIn.value.trim()) { toast("name, host and user are required"); return; }
      const body = { name, host: hostIn.value.trim(), user: userIn.value.trim(),
        port: parseInt(portIn.value, 10) || 22, key_var: keyVarIn.value.trim(),
        host_key: hkIn.value.trim(), share: shareIn.value.trim(), workdir: wdIn.value.trim(),
        description: descIn.value.trim(), exclusive: exclIn.checked,
        tags: tagsIn.value.split(",").map((t) => t.trim()).filter(Boolean) };
      // encoded like the test and delete calls: a raw `#` or `?` cut the path short and saved
      // the machine under whatever came before it
      savedToast(await api(`/api/settings/machines/${encodeURIComponent(name)}`, { method: "PUT", body }),
                 `machine ${name} saved`);
      [nameIn, hostIn, userIn, keyVarIn, wdIn, shareIn, descIn, tagsIn, hkIn].forEach((i) => (i.value = ""));
      portIn.value = "22"; exclIn.checked = false; reload();
    });
    // Behind a "+ add machine" disclosure, the shape the endpoint and model sections already
    // use. Eight inputs, a host-key textarea, two teaching paragraphs and a scan button stood
    // open at rest — a screen of form on every visit to Settings for something done once per
    // box. `edit` opens it prefilled, so nothing is harder to reach than it was.
    const form = el("details", { class: "panel mt", "data-add": "machine" },
      el("summary", {}, "add or edit by hand"),
      el("div", { class: "row mt", style: "flex-wrap:wrap;gap:6px" }, nameIn, hostIn, userIn, portIn),
      el("div", { class: "row mt", style: "flex-wrap:wrap;gap:6px" }, keyVarIn, wdIn, tagsIn),
      // R474: the two keys confused a first-time user — per-field teaching lines, not just
      // the card blurb. KEY_VAR names a Secret (the LOGIN key); the host key is the server's.
      el("div", { class: "muted small", style: "margin-top:3px" },
        el("code", {}, "KEY_VAR"), " = the NAME of a ",
        el("a", { href: "#/settings?section=secrets" }, "Secret"),
        " holding the private SSH login key (e.g. ", el("code", {}, "GPU_BOX_KEY"),
        ") — how the scheduler proves it may log in. Create the secret first; the machine ",
        "stays “no key_var” until it names one."),
      el("div", { class: "row mt", style: "flex-wrap:wrap;gap:6px" }, shareIn,
        el("span", { class: "muted small", style: "align-self:center" },
          "a share mounts at mnt/<name>/ for bound routines")),
      el("div", { class: "row mt" }, descIn),
      el("label", { class: "row mt", style: "gap:8px" }, exclIn,
        el("span", { class: "small" }, "exclusive — one job at a time: ", el("code", {}, "remote submit"),
          " queues a job behind the ones already running instead of launching it (a GPU box)")),
      el("div", { class: "field mt" }, el("span", {}, "host key (pinned server identity)"), hkIn),
      el("div", { class: "row mt" }, scanBtn, scanOut,
        el("span", { class: "muted small", style: "align-self:center" },
          "the SERVER's identity key — click scan to read and pin it over the network; ",
          "you normally never type here. Your login key does NOT go in this box (see ",
          el("code", {}, "KEY_VAR"), " above).")),
      el("div", { class: "row mt" }, saveBtn));
    machBox.append(el("div", { class: "row mt" }, wizBtn), form);
  });
}
