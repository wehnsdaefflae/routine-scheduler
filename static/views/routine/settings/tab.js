// The routine page's SETTINGS tab: one form over every setting, read against the routine's
// pattern and saved by one accept.
//
// Every control edits the draft (form.js); a changed value is marked where it sits and in the group
// that folds it away. What takes effect at once is an ACTION, not a setting: arming a one-shot, the
// recipe files, the gate's script, the routine's own secrets, clearing a cron its lane overrides.
//
// Each heading's `sec-<id>` anchor is where the setup check's remedies land (../remedies.js): reword
// a heading freely, keep its id. This module owns the one re-read of the setup surface after a
// change; the strip, the ability cards and the effective surface all paint that answer.

import { api } from "/static/data/api.js";
import { reveal } from "/static/lib/landing.js";
import { newestRead } from "/static/lib/latest.js";
import { el } from "/static/lib/util.js";
import { acceptBar } from "/static/views/routine/settings/accept-bar.js";
import { draftBanner } from "/static/views/routine/settings/draft-banner.js";
import { heldAccept } from "/static/views/routine/settings/held-accept.js";
import { patternBar } from "/static/views/routine/settings/pattern-bar.js";
import { createSettingsForm } from "/static/views/routine/settings/form.js";
import { abilitiesGroup } from "/static/views/routine/settings/abilities.js";
import { accessGroup } from "/static/views/routine/settings/access.js";
import { goalGroup } from "/static/views/routine/settings/goal.js";
import { identityGroup } from "/static/views/routine/settings/identity.js";
import { limitsGroup } from "/static/views/routine/settings/limits.js";
import { modelsGroup } from "/static/views/routine/settings/models.js";
import { scheduleGroup } from "/static/views/routine/settings/schedule.js";

/** A set of callbacks that are told together. */
function signal() {
  const listeners = new Set();
  return { on: (fn) => listeners.add(fn), tell: (value) => { for (const fn of listeners) fn(value); } };
}

/**
 * renderSettings(view, d, settings, host) → { refreshHead, refreshSurface, onRunFinished, dispose }
 *
 * `d` is the routine's detail read — kept current IN PLACE, because every group holds it —
 * and `settings` the settings document read with it. The page hands in what sits outside the tab:
 * `showName(name)`, `showStatus(detail)` and `repaintSetup(surface)`; `recipeFile` opens one file.
 *
 * Each group is `group(ctx)`. ctx: `slug`, `d`, `form`; `library` (a promise of the rules and shared
 * reminders); `onHead` / `onDetail` / `onSurface` (told after the matching re-read landed);
 * `onRunFinished` (told when a run of this routine ended);
 * `refreshHead`, `refreshSurface`; `jump(anchorId)`; `addDisposer`.
 */
export function renderSettings(view, d, settings, { slug, showName, showStatus, repaintSetup,
                                                    recipeFile }) {
  const form = createSettingsForm(slug, settings);
  const head = signal(), detail = signal(), surface = signal(), finished = signal();
  const headReads = newestRead(), surfaceReads = newestRead();
  const disposers = [form.dispose, headReads.dispose, surfaceReads.dispose];

  async function refreshSurface() {
    const isNewest = surfaceReads.begin();
    let next = null;
    try { next = await api(`/api/routines/${slug}/surface`); }
    catch { /* each reader then reads for itself, or says it is unavailable */ }
    if (!isNewest()) return;
    d.surface = next;
    repaintSetup(next);
    surface.tell(next);
  }

  /** Re-read the detail and repaint the status and the next fire. Resolves to it, or to null when
   *  the read failed: the page then keeps what it shows. */
  async function refreshHead() {
    const isNewest = headReads.begin();
    let next;
    try { next = await api(`/api/routines/${slug}`); } catch { return null; }
    if (isNewest()) {
      d.next_fire = next.next_fire;
      showStatus(next);
      head.tell();
    }
    return next;
  }

  /** After an accept, also for the readers that show more of the detail than the settings: a new
   *  webhook's URL, the conduct docs behind the ability cards. */
  async function reloadDetail() {
    const next = await refreshHead();
    if (!next) return;
    Object.assign(d, next, { surface: d.surface });
    detail.tell();
  }

  const ctx = {
    slug, d, form, refreshSurface, refreshHead,
    // one read for the page: the server lints the whole library to answer it
    library: api("/api/library").catch(() => ({ rules: [], reminders: [] })),
    onHead: head.on, onDetail: detail.on, onSurface: surface.on, onRunFinished: finished.on,
    addDisposer: (fn) => disposers.push(fn),
    jump: (id) => reveal(document.getElementById(id)),
  };
  detail.on(() => showName(d.name));

  const goal = goalGroup(ctx);
  const heldBanner = heldAccept(form);
  view.append(
    el("h2", { id: "sec-settings" }, "Settings"),
    el("p", { class: "set-desc muted small" },
      "Every control below edits a draft. A changed value is marked where it sits and in the "
      + "group that holds it; nothing reaches the routine until you accept the changes at the "
      + "foot of the page. A value that departs from the routine's pattern is marked as an "
      + "override, with the pattern's own value beside it."),
    draftBanner(form),
    heldBanner,
    patternBar(form),
    el("div", { class: "rgroups", "data-settings-groups": "" },
      scheduleGroup(ctx), goal.node, abilitiesGroup(ctx), accessGroup(ctx), limitsGroup(ctx),
      modelsGroup(ctx), identityGroup(ctx, { recipeFile })),
    acceptBar(form, {
      onAccepted: async (next) => {
        if (next.fields?.name) showName(next.fields.name);
        await reloadDetail();
        goal.reload();
        refreshSurface();
      },
      // the banner above the controls is the answer to a button at the foot of the screen, so the
      // reader is brought to it
      onHeld: async () => { await form.reload(); reveal(heldBanner); },
    }));

  return {
    refreshHead,
    refreshSurface,
    onRunFinished: () => { goal.reload(); form.reload(); finished.tell(); },
    dispose: () => { for (const fn of disposers) fn(); },
  };
}
