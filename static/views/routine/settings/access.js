// The SECRETS & ACCESS group: which of the shared store's secrets this routine's util calls may
// receive, the access requests declined FOREVER, and the routine's own private store.
//
// The first two are one setting, `grants` by entity id: `secret:<NAME>` rows are the exposure, and
// a FALSE row of any other class is a request declined for good. Each editor rebuilds when the
// other moves the draft. The routine's own secrets are no setting: a value set there is stored at
// once and never shown again.

import { el, skeleton } from "/static/lib/util.js";
import { settingsSection } from "/static/components/settings/section.js";
import { fieldBlock } from "/static/components/settings/field.js";
import { settingsGroup } from "/static/components/settings/group.js";
import { ownSecretsCard } from "/static/components/settings/routine-secrets.js";
import { declinedIds, declinedRows } from "/static/components/settings/grants.js";
import { exposureDials, exposureRows, secretStore } from
  "/static/components/settings/secret-exposure.js";

const SECRET = "secret:";

export function accessGroup(ctx) {
  const { slug, form } = ctx;
  let store = secretStore();         // the names the shared store holds, as a promise

  const exposure = fieldBlock(form, "grants", (value, set) => {
    const host = el("div", {}, skeleton(["50%"]));
    store.then((sec) => {
      const grants = value || {};
      const rows = exposureRows(grants);
      const names = [...new Set([...(sec.keys || []), ...Object.keys(rows)])].sort();
      host.replaceChildren(
        sec.error ? el("div", { class: "muted small" }, sec.error) : "",
        exposureDials(names, rows, (name, state) => {
          const next = { ...grants };
          if (state === null) delete next[`${SECRET}${name}`];
          else next[`${SECRET}${name}`] = state;
          set(next);
        }, { keys: sec.keys || [] }));
    });
    return host;
  }, { noWas: true });

  const declined = fieldBlock(form, "grants", (value, set) => {
    const grants = value || {};
    return declinedRows(declinedIds(grants), (eid) => {
      const next = { ...grants };
      delete next[eid];
      set(next);
    });
  }, { noWas: true });

  // A grant decided on the Decisions page lands in the routine while this page is open. It is saved
  // before the event is published, so one re-read suffices.
  const onBus = (e) => {
    if (e.detail?.event === "question_answered" && e.detail.routine === slug) {
      store = secretStore();
      form.reload();
      ctx.refreshSurface();
    }
  };
  window.addEventListener("rsched-bus", onBus);
  ctx.addDisposer(() => window.removeEventListener("rsched-bus", onBus));

  return settingsGroup({
    form, title: "Secrets & access", hint: "shared-store exposure · its own credentials · settled denials",
    keys: ["grants"],
    digest: () => {
      const n = declinedIds(form.get("grants")).length;
      return n ? `${n} declined forever` : "nothing declined";
    },
    sections: [
      ...settingsSection({ title: "Secret exposure", id: "secret-exposure" },
        ["which of the SHARED store's secrets this routine's util calls may receive. An undecided ",
         "secret is asked about the FIRST time a util call declares it — a blocking access request, ",
         "whose answer is remembered here. Manage the secrets themselves in ",
         el("a", { href: "#/settings?section=secrets" }, "Settings → Secrets"), "."],
        exposure.node),
      ...settingsSection({ title: "Own secrets", id: "own-secrets" },
        ["the private half of the two-scope store: credentials belonging to THIS routine, as ",
         "opposed to the shared-store names it is exposed to above. Setting or removing one takes ",
         "effect at once — it is a credential, not a setting."],
        ownSecretsCard(slug)),
    ],
    more: [
      ...settingsSection({ title: "Declined access", id: "declined-access" },
        ["access this routine's requests were declined FOREVER — it no longer asks for these; the ",
         "engine refuses them. Removing a row returns the entity to undecided (requestable again)."],
        declined.node),
    ],
  });
}
