// The one-line notes under a util's or a command's output that say what is NOT in it: where output
// too long to show was saved, and what compressing it for the model did.

/** A `full_output` pointer as a line: output too large for the observation is saved whole under
 *  .util_outputs/, so the elided middle still exists on disk. "" when nothing was cut. */
export function fullOutput(p) {
  const saved = ["stdout", "stderr"].filter((k) => p?.[k])
    .map((k) => `${k} → ${p[k]} (${p[`${k}_chars`]} chars)`);
  return saved.length ? `\n[full output saved] ${saved.join(", ")}` : "";
}

/** A compression record as a line, or "". It names the engine that ran (`json` minification, or
 *  the `logs` excerpt), because their guarantees differ. For the operator only: the model's
 *  conversation never carries it. */
export function compressionInfo(c) {
  if (!c) return "";
  const kind = c.kind ? ` ${c.kind}` : "";
  const size = c.baseline_chars == null ? ""
    : ` · preview ${c.baseline_chars} → ${c.candidate_chars} chars`
      + ` · ~${c.estimated_tokens_saved} tokens potentially saved (estimate)`;
  const took = c.elapsed_ms == null ? "" : ` · ${c.elapsed_ms} ms`;
  return `\n[compression: ${c.status}${kind}]${size}${took}${c.reason ? ` · ${c.reason}` : ""}`;
}
