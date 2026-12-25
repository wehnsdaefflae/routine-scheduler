// The fleet's TOKEN PACE chip at the head of Stats: the tokens every routine used this month, and
// where that rate lands by month end. Tokens, not volume, because a subscription's window is spent
// in them, by every routine at once. It names no ceiling: the one that binds belongs to the model
// gateway, and the reader compares with whatever they hold.

import { fmtNum } from "/static/lib/format.js";
import { el } from "/static/lib/util.js";
import { readOrNull } from "/static/views/stats/parts.js";

/** The chip, hidden until the reading arrives and for good when there is nothing to say. */
export function tokenPaceChip() {
  const chip = el("span", { class: "chip bare", hidden: true });
  readOrNull("/api/routines-token-pace").then((pace) => {
    const { tokens, projected_tokens: projected } = pace?.fleet || {};
    if (!tokens) return;
    // early in the month the server withholds the projection, so neither is one made up here
    chip.textContent = projected
      ? `${fmtNum(tokens)} tok · ~${fmtNum(projected)} by month end`
      : `${fmtNum(tokens)} tok this month`;
    chip.title = "every routine's tokens this month, from the durable usage stream"
      + (projected
        ? " — and this month's rate carried to month end. A projection, not a ceiling: a "
          + "subscription's own window is on the model gateway's panel."
        : ". Too early in the month to project from.");
    chip.hidden = false;
  });
  return chip;
}
