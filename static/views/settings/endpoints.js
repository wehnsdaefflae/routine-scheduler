// Settings → LLM endpoints: the transports, then the model catalog and the instance's model
// pointers, which one read of /api/settings/endpoints answers together. An endpoint is HOW to
// reach a provider (kind, base_url, credential); a model is a named entry bound to one.

import { addEndpointForm, endpointCard } from "/static/views/settings/endpoint-card.js";
import { modelIdListings } from "/static/views/settings/model-id-picker.js";
import { modelPointerPanels } from "/static/views/settings/model-pointers.js";
import { modelCatalog } from "/static/views/settings/models.js";
import { panelSection } from "/static/views/settings/panel.js";
import { el } from "/static/lib/util.js";

/** Every save here reloads the whole section: a model change moves the pointer pickers too. */
export function renderEndpoints(view) {
  view.append(el("div", { class: "set-desc muted small" },
    "Model transports only — the scheduler is the only harness. None are configured by default; ",
    "add the ones you use. Each kind needs a different credential (shown per endpoint)."));
  const listings = modelIdListings();
  return panelSection(view, "/api/settings/endpoints", null, (box, data, reload) => {
    const { endpoints, models } = data;
    box.replaceChildren(...[
      endpoints.length ? null
        : el("div", { class: "muted small" }, "no endpoints yet — add one below."),
      ...endpoints.map((ep) => endpointCard(ep, { listings, reload })),
      addEndpointForm({ listings, reload }),
      modelCatalog({ endpoints, models, listings, reload }),
      ...modelPointerPanels(data, reload),
    ].filter(Boolean));
  }, { cls: null });
}
