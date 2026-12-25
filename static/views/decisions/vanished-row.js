// What a 404 MEANS on the pending band — one guard, so the meaning cannot drift between cards.
//
// Every card on this band posts to `/api/pending-creations/<id>/...`, and that route answers 404
// exactly when `pending.load` finds nothing: the row was discarded in another tab, or consumed by
// the run it belonged to. So a 404 is not a refusal of the click — it is the ROW being gone, and
// handing the click back offers the one action the server can only ever refuse. F986 measured it
// on the recipe-revision card: the operator clicked `apply it`, read the 404, clicked again 29 s
// later and read the identical 404, because the catch re-enabled the button every time.
//
// Every OTHER failure leaves the row where it is — a 500 or a dropped connection says nothing
// about the store — so those keep the toast and the handed-back controls. That is F885's rule for
// the 409 case applied to the status that means the opposite.
//
// ONE MODULE because the operator ruled it (D324): F986 shipped the fix on one card and left five
// siblings treating every non-2xx identically, and five independent catches are five places the
// predicate can drift. The decision names the cost it buys — all six cards change what they do
// when a row vanishes under the cursor — and the single helper is what makes that one behaviour
// rather than six.

import { toast, toastError } from "/static/lib/util.js";

/** Did this failure mean THE ROW IS GONE? The one predicate; never a message match.
 *
 * `api()` puts the HTTP status on the error it throws (`static/data/api.js`), which is the only
 * reading that survives a reworded server detail.
 */
function rowIsGone(err) {
  return err?.status === 404;
}

/** Handle one failed band action. Returns true when it was handled as a VANISHED ROW.
 *
 * A vanished row says so out loud and reloads the band — a card that simply disappears reads as
 * success — and hands nothing back, because there is nothing left to click. Anything else is
 * toasted and the caller re-enables its own controls, which only the caller knows how to do
 * (an open editor holding typed words must keep its controls suppressed, F885).
 */
export async function handleBandFailure(err, { what = "that proposal", reload, onChanged } = {}) {
  if (!rowIsGone(err)) {
    toastError(err, 5000);
    return false;
  }
  toast(`${what} is no longer there — nothing was done`, 5000);
  await reload?.();
  onChanged?.();
  return true;
}
