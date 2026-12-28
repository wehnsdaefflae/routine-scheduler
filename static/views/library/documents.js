// Each kind of library document as the editor opens it: where its text is read from and written to,
// what deleting it costs, and what its kind adds to the editor.

import { api } from "/static/data/api.js";
import { el } from "/static/lib/util.js";
import { bindPanel } from "/static/views/library/bind.js";
import { confirmDelete } from "/static/views/library/confirm-delete.js";
import { impactPanel } from "/static/views/library/impact.js";
import { requiresPanel } from "/static/views/library/requires.js";

const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;

const put = (path, body) => api(path, { method: "PUT", body });
const digestField = (digest) => (digest ? { impact_digest: digest } : {});

// How each kind that has an editor reads its document: `(slug, library) → what showEditor takes`,
// where `library` is the `/api/library` answer.
const READERS = { workflow, rule, permission, playbook, util };

/** Whether `kind` has an editor. A settings pattern has none: it unfolds in its own row. */
export const isEditable = (kind) => Object.hasOwn(READERS, kind);

/** The stored document `slug` of `kind`, as `showEditor` takes it. */
export const readDocument = (kind, slug, library) => READERS[kind](slug, library);

/** A workflow reaches nobody retroactively — a routine is born from one and keeps its own recipe —
 *  so it has no impact to preview. */
async function workflow(slug) {
  const path = `/api/workflows/${slug}`;
  const doc = await api(path);
  return { label: `workflow: ${slug}`, content: doc.content, log: doc.log, lang: "python",
    save: (content) => put(path, { content }),
    // `converse` is undeletable: every conversation is made from it
    remove: slug === "converse" ? null : () => confirmDelete(path,
      `Delete workflow "${slug}"? Routines born from it keep their own `
      + "recipes. A seed pattern returns at the next daemon boot.") };
}

async function rule(slug) {
  const path = `/api/library/rules/${slug}`;
  const doc = await api(path);
  return { label: `rule: ${slug}`, content: doc.content, log: doc.log,
    // A rule binds nobody until somebody binds it, and one card per routine is a shape nobody
    // clicks through — so the binding lives here, on the rule, as one act.
    extra: bindPanel(slug).node,
    impact: impactPanel("rules", slug),
    save: (content, digest) => put(path, { content, ...digestField(digest) }),
    remove: () => confirmDelete(path,
      `Delete rule "${slug}"? Every routine holding it loses it at `
      + "the next run; a seed rule returns at the next daemon boot.") };
}

/** A permission doc cannot be deleted: it is a capability's own conduct text. */
async function permission(slug, library) {
  const path = `/api/library/permissions/${slug}`;
  const doc = await api(path);
  const requires = requiresFor(doc.requires || {}, library);
  return { label: `permission: ${slug}`, content: doc.content, log: doc.log, extra: requires.node,
    impact: impactPanel("permissions", slug),
    save: (content, digest) =>
      put(path, { content, requires: requires.value(), ...digestField(digest) }) };
}

async function util(name) {
  const path = `/api/library/utils/${name}`;
  const doc = await api(path);
  return { label: `util: ${name} (selftest-gated)`, content: doc.content, lang: "python",
    impact: impactPanel("utils", name),
    save: (content, digest) => put(path, { content, ...digestField(digest) }),
    remove: () => confirmDelete(path,
      `Delete util "${name}"? Every routine loses it at its next run. `
      + "It is git-versioned — recoverable from history.") };
}

/** A playbook is picked up per conversation and held by nobody, so it has no impact either. The
 *  editor edits its MAIN.md; the detail files beside it are read-only here. */
async function playbook(slug) {
  const path = `/api/playbooks/${slug}`;
  const doc = await api(path);
  return { label: `playbook: ${slug} (MAIN.md)`, content: doc.content, log: doc.log,
    extra: doc.details?.length ? detailFiles(path, doc.details) : null,
    save: (content) => put(path, { content }),
    remove: () => confirmDelete(path,
      `Delete playbook "${slug}"? It is git-versioned — recoverable from history.`) };
}

function detailFiles(path, names) {
  return el("div", { class: "panel", style: "margin-bottom:10px" },
    el("div", { class: "lbl" }, "on-demand detail files (read-only — revised by Update playbook)"),
    names.map((name) => detailFile(`${path}/detail/${encodeURIComponent(name)}`, name)));
}

/** A detail file's name, which unfolds its text — read on the first opening. */
function detailFile(path, name) {
  const pre = el("pre", { class: "prose small",
    style: "display:none;white-space:pre-wrap;max-height:300px;overflow:auto;margin:6px 0" });
  const link = el("a", { href: "#", onclick: async (e) => {
    e.preventDefault();
    if (pre.style.display !== "none") { pre.style.display = "none"; return; }
    if (!pre.textContent) {
      try { pre.textContent = (await api(path)).content || "(empty)"; }
      catch (err) { pre.textContent = err.message; }
    }
    pre.style.display = "block";
  } }, name);
  return el("div", {}, link, pre);
}

const requiresFor = (requires, library) => requiresPanel(requires, {
  gatedActions: library.capability_actions, utilNames: library.utils.map((u) => u.name) });

// The library linter requires `effect:` — the on/off control is labelled with it — so a template
// without it would be refused on its first save.
const EFFECT = "effect:\n  with: <what a routine holding it does>\n"
  + "  without: <what it does without it>\n  when: <when to hold it>\n";
const TEMPLATE = {
  permission: `---\n${EFFECT}tags: [conduct, capability, draft]\nrequires: {}\n---\n`
    + "# permission: <name> — <one-line summary of the conduct>\n\n"
    + "Short conduct instructions — at most 1,000 characters reach the prompt while the doc "
    + "is held.\nTick what the instructions presume in the requires panel above.\n",
  rule: `---\n${EFFECT}tags: [conduct, principle, draft]\n---\n`
    + "# rule: <name> — <one-line summary of the principle>\n\n"
    + "The principle: when it applies, what it looks like in action, what to avoid.\n"
    + "Write the GENERAL form — every routine holding it reads this same text and applies\n"
    + "it to its own case. Name no tool and no routine.\n",
};

/** A fresh rule or permission doc as `showEditor` takes it: a template and a field for its slug.
 *  `created(slug)` is awaited once the first save is through. Nobody holds it yet, so it has no
 *  impact to preview. */
export function newDocument(kind, library, created) {
  const slugIn = el("input", { placeholder: "kebab-case-slug", style: "width:240px" });
  const requires = kind === "permission" ? requiresFor({}, library) : null;
  return { label: `new ${kind}`, content: TEMPLATE[kind],
    extra: el("div", {},
      el("div", { class: "panel", style: "margin-bottom:10px" },
        el("div", { class: "lbl" }, "slug — the doc's file name in the library"), slugIn),
      requires?.node),
    save: async (content) => {
      const slug = slugIn.value.trim();
      if (!SLUG.test(slug)) throw new Error("slug must be kebab-case (a-z, 0-9, dashes)");
      await put(`/api/library/${kind}s/${slug}`,
        { content, ...(requires ? { requires: requires.value() } : {}) });
      await created(slug);
    } };
}
