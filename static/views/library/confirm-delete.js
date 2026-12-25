// The one way a library document is deleted: say what it costs, then ask, then delete.

import { confirmDialog } from "/static/components/ui/dialog.js";
import { api } from "/static/data/api.js";

/** Delete what `path` names once the reader confirms `message`, which says what the deletion costs
 *  and what, if anything, brings the document back. Resolves to the server's answer, or null when
 *  the reader backed out; a refused deletion throws. */
export async function confirmDelete(path, message) {
  if (!(await confirmDialog(message, { confirmLabel: "delete" }))) return null;
  return api(path, { method: "DELETE" });
}
