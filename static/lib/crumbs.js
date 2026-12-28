// The breadcrumb of a hash path, from the URL alone: no page has to be read to say where it is.

import { fmtAbs } from "/static/lib/format.js";

// A top segment whose page is not called what its address is; any other names itself, capitalised,
// so a route added later never announces somebody else's page.
const TITLES = { "": "Conversations", questions: "Decisions" };
const titleOf = (top) => TITLES[top] ?? top.charAt(0).toUpperCase() + top.slice(1);

// The pages addressed `#/<top>/<name>…`, and how many names the trail shows.
const NAMED_DEPTH = { changes: 1, help: 1, conversations: 1, library: 2, machine: 1 };

// A truncated link can carry a broken escape, and decodeURIComponent THROWS on one: such a segment
// is shown as typed.
const decode = (segment) => { try { return decodeURIComponent(segment); } catch { return segment; } };

/** `[{ label, href? }]`, outermost first; `href` is where a parent segment links back to. */
export function crumbsFor(path) {
  const [top = "", ...rest] = path.replace(/^#\/?/, "").split("/").filter(Boolean).map(decode);
  const routines = { label: "Routines", href: "#/routines" };
  if (top === "routine") return [routines, { label: rest[0] || "" }];
  if (top === "run") {
    const [slug, ts] = (rest[0] || "").split(":");
    return [routines, { label: slug || "run", href: slug ? `#/routine/${slug}` : null },
      { label: ts ? `run ${fmtAbs(ts)}` : "run" }];
  }
  const names = rest.slice(0, NAMED_DEPTH[top] ?? 0);
  return [{ label: titleOf(top), href: names.length ? `#/${top}` : null },
    ...names.map((label) => ({ label }))];
}
