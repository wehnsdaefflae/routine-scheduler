// "Only the newest read paints": reads overlap — a bus tick's, a click's, a filter's — and answer
// in their own time, so the one begun last is the only one that may touch the page.

/** A guard for one surface's reads. `begin()` starts a read and returns `isNewest()`, which stays
 *  true until a later read begins or `dispose()` retires the surface (its view's teardown). Ask it
 *  after EVERY await, the failure path included:
 *
 *    const isNewest = reads.begin();
 *    try { data = await api(…); } catch (err) { if (isNewest()) sayFailed(err); return; }
 *    if (isNewest()) paint(data);
 */
export function newestRead() {
  let newest = null;
  let disposed = false;
  return {
    begin() {
      const mine = {};
      newest = mine;
      return () => !disposed && mine === newest;
    },
    dispose() { disposed = true; },
  };
}
