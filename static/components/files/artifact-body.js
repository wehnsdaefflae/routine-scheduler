// One artifact rendered inline by its type, from the object URL its bytes were fetched into.

import { liveDocument, isLiveArtifact } from "/static/components/files/live-frame.js";
import { md } from "/static/lib/md.js";
import { el } from "/static/lib/util.js";

const IMG = new Set(["png", "jpg", "jpeg", "gif", "webp", "svg", "ico", "bmp"]);
const AUDIO = new Set(["mp3", "wav", "ogg", "m4a", "flac"]);
const VIDEO = new Set(["mp4", "webm", "mov"]);
const TEXTUAL = new Set(["txt", "log", "py", "js", "ts", "sh", "yaml", "yml", "toml", "ini",
                         "xml", "sql", "css", "diff", "patch", "env", "conf", "jsonl",
                         "md", "csv", "tsv", "json"]);
const MAX_ROWS = 200, MAX_COLS = 30;

const extension = (name) => (name.split(".").pop() || "").toLowerCase();

/** The glyph a file name's type goes by in the list. */
export function artifactIcon(name) {
  const ext = extension(name);
  return IMG.has(ext) ? "🖼" : AUDIO.has(ext) ? "🔊" : VIDEO.has(ext) ? "🎞"
    : ext === "pdf" ? "📕" : ext === "html" ? "🌐" : ext === "md" ? "📄"
    : ext === "csv" || ext === "tsv" ? "🧮" : ext === "json" ? "{}" : "📎";
}

/** The body for `item` (`{ path, name }`), whose bytes are at `url`. An html page renders in a
 *  sandboxed frame (scripts yes, same-origin no: an artifact can never read the console's token;
 *  downloads yes, so an interactive page can hand its reader's work back), a `.live.html` one in the
 *  live renderer, sized to its content. */
export async function artifactBody(item, url) {
  const ext = extension(item.name);
  const live = isLiveArtifact(item.path);
  if (live || TEXTUAL.has(ext)) {
    const text = await (await fetch(url)).text();
    return live ? liveDocument(text, text) : textBody(ext, text);
  }
  if (ext === "html") {
    return el("iframe", { class: "art-frame", sandbox: "allow-scripts allow-downloads", src: url });
  }
  if (IMG.has(ext)) return el("img", { class: "art-img", src: url, alt: item.name });
  if (ext === "pdf") return el("iframe", { class: "art-frame tall", src: url });
  if (AUDIO.has(ext)) return el("audio", { controls: true, src: url });
  if (VIDEO.has(ext)) return el("video", { class: "art-img", controls: true, src: url });
  return el("div", { class: "faint" }, "no inline view for this type — download below");
}

function textBody(ext, text) {
  if (ext === "md") return el("div", { class: "prose" }, md(text));
  if (ext === "csv" || ext === "tsv") return table(delimitedRows(text, ext === "csv" ? "," : "\t"));
  return el("pre", { class: "art-pre" }, ext === "json" ? indentedJson(text) : text);
}

/** JSON indented, or the text as it is when it does not parse: a file one comma off is still worth
 *  reading. */
function indentedJson(text) {
  try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; }
}

function table(rows) {
  return el("div", { class: "art-scroll" }, el("table", { class: "art-table" },
    rows.map((cells, i) => el("tr", {},
      cells.slice(0, MAX_COLS).map((c) => el(i === 0 ? "th" : "td", {}, c))))));
}

/** The rows of delimited text as every csv writer produces it (RFC 4180): a quoted field may hold the
 *  separator, a doubled quote and a line break. Blank lines are skipped, and parsing stops at the
 *  number of rows the table shows. */
function delimitedRows(text, sep) {
  const rows = [];
  let row = [], field = "", quoted = false;
  const endRow = () => {
    row.push(field);
    if (row.length > 1 || row[0] !== "") rows.push(row);
    row = [];
    field = "";
  };
  for (let i = 0; i < text.length && rows.length < MAX_ROWS; i++) {
    const c = text[i];
    if (quoted) {
      if (c !== '"') field += c;
      else if (text[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (c === '"' && field === "") quoted = true;
    else if (c === sep) { row.push(field); field = ""; }
    else if (c === "\n") endRow();
    else if (c !== "\r") field += c;
  }
  if (rows.length < MAX_ROWS && (field || row.length)) endRow();
  return rows;
}
