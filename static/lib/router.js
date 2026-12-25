// The location hash: a PATH the route table matches plus a query a view keeps its state in, e.g.
// `#/messages?type=finding&status=open`. A filter or a selection is rewritten in place (no
// hashchange, so the view keeps its DOM); a move to another view is a real navigation, so Back
// works.

/** `{ path, query }` of a hash; an empty one is `#/`. */
export function parseHash(hash = location.hash) {
  const h = hash || "#/";
  const qi = h.indexOf("?");
  const path = (qi === -1 ? h : h.slice(0, qi)) || "#/";
  const query = {};
  if (qi !== -1) for (const [k, v] of new URLSearchParams(h.slice(qi + 1))) query[k] = v;
  return { path, query };
}

/** The hash of `path` with `query`; an empty, null or undefined value drops its key. */
function buildHash(path, query = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query))
    if (v !== "" && v !== null && v !== undefined) params.set(k, v);
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

/** Merge `updates` into the current query, in place — or, with `push`, as a navigation that
 *  re-renders the view. An empty value drops its key. */
export function setQuery(updates, { push = false } = {}) {
  const { path, query } = parseHash();
  const next = { ...query, ...updates };
  if (push) navigate(path, next);
  else replaceHash(path, next);
}

/** Go to another view; Back returns here. */
export function navigate(path, query = {}) {
  location.hash = buildHash(path, query);
}

/** Tear down and re-render the CURRENT view without a page load: the router re-reads the hash on
 *  any hashchange, a synthetic one included. */
export function remount() {
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

/** Rewrite the whole hash in place, so a view's deep state (an open editor) is addressable
 *  without tearing the view down. */
export function replaceHash(path, query = {}) {
  history.replaceState(history.state, "", location.pathname + location.search + buildHash(path, query));
}
