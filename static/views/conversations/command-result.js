// The result of a USER COMMAND — a slash command the person typed — as one visible block: it is the
// answer they asked for, so it never folds away with the model's own work. One rendering per kind of
// RECORDED observation, retired kinds included: an old transcript still holds them.

import { elsewhereNote, observationText } from "/static/components/transcript/obs-text.js";
import { compressionInfo, fullOutput } from "/static/lib/output-notes.js";
import { el } from "/static/lib/util.js";

function utilText(p) {
  if (p.source != null) return p.source;
  if (p.listing != null) return p.listing;
  return (p.stdout || "(no stdout)") + (p.stderr ? `\n[stderr]\n${p.stderr}` : "")
    + fullOutput(p.full_output) + compressionInfo(p.compression);
}

function memoryWriteText(p) {
  const done = p.deleted ? "deleted" : p.created ? "created" : "revised";
  return `note ${p.name}.md ${done}`;
}

function resultText(p) {
  if (p.error) return `✕ ${p.error}`;
  if (p.kind === "util" && !p.jail_refused) return utilText(p);
  if (p.kind === "read_file") {
    return (p.files
      ? p.files.map((f) => `--- ${f.path}\n${f.error || f.content || ""}`).join("\n\n")
      : (p.content ?? "")) + elsewhereNote(p);
  }
  if (p.kind === "view_image") {
    // for a typed command the paths and any description are the answer; the transcript draws the image
    return (p.files || []).map((f) => f.error ? `${f.path}: ${f.error}`
      : f.text ? `${f.path}:\n${f.text}` : f.path).join("\n\n");
  }
  if (p.kind === "write_file") return `wrote ${p.bytes} bytes to ${p.path}${elsewhereNote(p)}`;
  if (p.kind === "edit_file") {
    return `replaced ${p.replacements} occurrence(s) in ${p.path}${elsewhereNote(p)}`;
  }
  if (p.kind === "llm") return p.reply || "";
  if (p.kind === "memory_read" && p.search == null && p.grep == null) {
    return p.missing ? `no note ${p.name}` : (p.content || "");
  }
  if (p.kind === "memory_write") return memoryWriteText(p);
  return observationText(p);   // every other kind reads as its transcript row does
}

/** The block for one observation payload `p`. */
export function commandResult(p) {
  return el("div", { class: `ev cmd-result${p.error ? " err" : ""}` },
    el("pre", {}, String(resultText(p))));
}
