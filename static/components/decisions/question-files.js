// Where a DECISION's own files are served from — the one answer every card surface asks, so a
// picture a run wrote into its question is shown the same way on the Decisions page, in the pinned
// panel and in the conversation thread.
//
// A question record names its asker (`routine`, with `conversation` marking which home) and, for a
// question a run filed, that run (`run_id`). The run's own route serves what the routine may read,
// which is where a run writes a crop or a screenshot; without a run id — a standing proposal, an
// audit decision — the home's artifact door serves `artifacts/` and `attachments/`, and nothing
// else of the directory.

/** `fileUrl(rel)` for the files of the question `q`, or null when it names no asker at all — then
 *  a picture in its text keeps its alt text rather than pointing at a route that cannot exist. */
export function questionFileUrl(q) {
  const path = (rel) => `?path=${encodeURIComponent(rel)}`;
  const runId = q?.run_id ? String(q.run_id) : "";
  if (runId) return (rel) => `/api/runs/${encodeURIComponent(runId)}/file${path(rel)}`;
  const slug = q?.routine ? String(q.routine) : "";
  if (!slug) return null;
  const home = q.conversation ? "conversations" : "routines";
  // the routines door splits its two kinds of file: an upload is never a deliverable
  if (home === "routines") {
    return (rel) => `/api/routines/${encodeURIComponent(slug)}/`
      + `${rel.startsWith("attachments/") ? "attachment" : "artifact"}${path(rel)}`;
  }
  return (rel) => `/api/conversations/${encodeURIComponent(slug)}/file${path(rel)}`;
}
