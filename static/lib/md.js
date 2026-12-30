// Minimal markdown → DOM for model- and operator-written prose, and the one sanctioned innerHTML
// pathway of the console (util.js el() is textContent-only): the text is HTML-escaped FIRST, so
// only the transforms below can introduce markup, and link schemes are whitelisted.
//
// Understood: **bold**, *italic*, `code`, ``` fences, [text](http…), ![alt](image), bare URLs,
// # ## ### headings, - * 1. lists, GFM pipe tables, > quotes and paragraphs. Anything else — a
// malformed table included — stays literal text. mdInline() keeps the inline subset, with no block
// elements.
//
// An image is the one transform whose source may be a FILE of the run's rather than a URL. Such a
// token is rendered WITHOUT a `src` (the path rides `data-src`), because the route that serves it
// is authed and an `<img src>` carries no Authorization header: a host mounts it through the
// console's authed fetch (components/files/inline-images.js). So prose rendered by a surface that
// does not mount them is never a page of broken pictures — it shows their alt text.

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ESC[c]);

/** A bare URL as `[link, trail]`: the punctuation at its end belongs to the sentence, up to a
 *  closing paren the URL itself opened (Wikipedia-style). */
function splitTrail(url) {
  const count = (s, ch) => s.split(ch).length - 1;
  let end = url.length;
  while (/[.,;:!?)]/.test(url.charAt(end - 1))) {
    const link = url.slice(0, end);
    if (link.endsWith(")") && count(link, "(") >= count(link, ")")) break;
    end -= 1;
  }
  return [url.slice(0, end), url.slice(end)];
}

const anchor = (href, text) =>
  `<a href="${href}" target="_blank" rel="noopener noreferrer">${text}</a>`;

//: A path INSIDE the run's own directory — the form `![shot](artifacts/x.png)` takes. Narrow on
//: purpose: no scheme, no leading slash, no `..`, and only the characters a stored file has.
const OWN_FILE = /^[\w][\w.\/-]*$/;

/** The `<img>` for one image token, on ALREADY-ESCAPED `src`/`alt`, or "" for a source this
 *  renderer will not point an image at — which leaves the token as the literal text it was.
 *
 *  A remote picture carries its own address: the console's CSP allows an image from anywhere, and
 *  no referrer rides along. A file of the RUN's is served by an AUTHED route, and an `<img src>`
 *  carries no Authorization header — so it is left with no `src` at all, naming the file in
 *  `data-src` for the host that mounts it (components/files/inline-images.js). An unmounted one
 *  therefore fetches nothing and shows its alt text, instead of a broken picture.
 */
function imageTag(src, alt) {
  const label = alt || src;
  if (/^https?:\/\//.test(src)) {
    return `<img class="md-img" src="${src}" alt="${label}" title="${src}" `
      + 'loading="lazy" referrerpolicy="no-referrer">';
  }
  if (OWN_FILE.test(src) && !src.includes("..")) {
    return `<img class="md-img" data-src="${src}" alt="${label}" title="${src}">`;
  }
  return "";
}

/** The inline transforms, on an ALREADY-ESCAPED line. Code spans and then written links are held
 *  out as placeholders, so no later transform reaches into them. */
function inline(s) {
  const codes = [];
  s = s.replace(/`([^`\n]+)`/g, (_, c) => `\x00${codes.push(c) - 1}\x00`);
  // Every finished tag is held out as a placeholder, so no later transform reaches into an
  // attribute: the bare-URL rule would otherwise linkify the address inside an <img src>.
  const tags = [];
  const hold = (html) => `\x01${tags.push(html) - 1}\x01`;
  // an IMAGE first: `![alt](https://…)` would otherwise match the written-link rule as `!<a …>`
  s = s.replace(/!\[([^\]\n]*)\]\(([^)\s]+)\)/g, (whole, alt, src) => {
    const tag = imageTag(src, alt);
    return tag ? hold(tag) : whole;     // a source we will not point an image at stays literal
  });
  s = s
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*\s][^*\n]*?)\*/g, "<em>$1</em>")
    .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+|mailto:[^)\s]+)\)/g, anchor("$2", "$1"));
  s = s.replace(/<a\b[^>]*>.*?<\/a>/g, (a) => hold(a));
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<]+)/g, (_, pre, bare) => {
    const [url, trail] = splitTrail(bare);
    return `${pre}${anchor(url, url)}${trail}`;
  });
  s = s.replace(/\x01(\d+)\x01/g, (_, i) => tags[+i]);
  return s.replace(/\x00(\d+)\x00/g, (_, i) => `<code>${codes[+i]}</code>`);
}

/** One RAW table row as trimmed cells: an optional outer pipe on each side dropped, `\|` a
 *  literal pipe. Each cell is escaped at render. */
function cells(line) {
  const out = [];
  let cur = "";
  const s = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  for (let i = 0; i < s.length; i++) {
    if (s[i] === "\\" && s[i + 1] === "|") { cur += "|"; i++; }
    else if (s[i] === "|") { out.push(cur.trim()); cur = ""; }
    else cur += s[i];
  }
  out.push(cur.trim());
  return out;
}

/** Per-column alignment from the `---|:-:` row under a table header, null when `line` is not one:
 *  it needs a separator in every cell and, as in GFM, the header's cell count. */
function alignments(line, count) {
  if (!/^\s*\|?[\s:|-]+\|?\s*$/.test(line) || !line.includes("-")) return null;
  const seps = cells(line);
  if (seps.length !== count || !seps.every((c) => /^:?-+:?$/.test(c))) return null;
  return seps.map((c) => (c.startsWith(":") && c.endsWith(":") ? "center"
    : c.endsWith(":") ? "right" : null));
}

// The fence's info string rides the block as `data-lang`: a host that renders a particular fence
// as something other than code (a ```live block, components/files/live-frame.js) finds it there.
// It is narrowed to a plain word, so it can never carry markup into the tag.
const LANG = /^[a-z0-9][a-z0-9+#-]{0,19}$/;

function fenceBlock(body, lang) {
  const tag = LANG.test(lang) ? `<pre data-lang="${lang}">` : "<pre>";
  return `${tag}<code>${body.join("\n")}</code></pre>`;
}

const cell = (tag, body, align) =>
  `<${tag}${align ? ` style="text-align:${align}"` : ""}>${inline(esc(body))}</${tag}>`;

// An ordered list keeps the numbers it was WRITTEN with: a list whose items are separated by blank
// lines becomes one <ol> per item, and each would otherwise restart at 1.
function listBlock({ tag, items }) {
  const first = items[0].num;
  const lis = items.map(({ html, num }) =>
    num != null ? `<li value="${num}">${html}</li>` : `<li>${html}</li>`).join("");
  return `<${tag}${first != null ? ` start="${first}"` : ""}>${lis}</${tag}>`;
}

/** The table whose header is `lines[at]`, and the index of the first line after it. Body rows are
 *  padded or cut to the header's width. */
function tableBlock(lines, at, aligns) {
  const head = cells(lines[at]);
  const rows = [];
  let i = at + 2;
  for (; i < lines.length && lines[i].trim() && lines[i].includes("|"); i++) {
    const row = cells(lines[i]).slice(0, head.length);
    while (row.length < head.length) row.push("");
    rows.push(row);
  }
  const line = (tag, row) => `<tr>${row.map((v, c) => cell(tag, v, aligns[c])).join("")}</tr>`;
  const html = `<div class="tablewrap"><table class="list"><thead>${line("th", head)}</thead><tbody>`
    + `${rows.map((r) => line("td", r)).join("")}</tbody></table></div>`;
  return { html, next: i };
}

/** The quote starting at `lines[at]`, its body parsed as markdown with one `>` off each line, and
 *  the index of the first line after it. */
function quoteBlock(lines, at, depth) {
  const quoted = [];
  let i = at;
  for (; i < lines.length && lines[i].trim().startsWith(">"); i++) {
    quoted.push(lines[i].trim().replace(/^>\s?/, ""));
  }
  return { html: `<blockquote>${mdToHtml(quoted.join("\n"), depth + 1)}</blockquote>`, next: i };
}

const MAX_QUOTE_DEPTH = 4;   // `>>>>…` must not recurse away

function mdToHtml(text, depth = 0) {
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let para = [], list = null, fence = null, lang = "";
  const flush = () => {
    if (para.length) { out.push(`<p>${para.join("<br>")}</p>`); para = []; }
    if (list) { out.push(listBlock(list)); list = null; }
  };
  const item = (tag, body, num) => {
    if (para.length || list?.tag !== tag) { flush(); list = { tag, items: [] }; }
    list.items.push({ html: inline(esc(body)), num });
  };
  let i = 0;
  const block = ({ html, next }) => { flush(); out.push(html); i = next - 1; };
  for (; i < lines.length; i++) {
    const raw = lines[i];
    const t = raw.trim();
    if (fence) {
      if (t.startsWith("```")) { out.push(fenceBlock(fence, lang)); fence = null; }
      else fence.push(esc(raw));
      continue;
    }
    let m, aligns;
    if (t.startsWith("```")) {
      flush();
      fence = [];
      lang = t.slice(3).trim().toLowerCase();
    } else if (!t) flush();
    else if ((m = /^(#{1,3})\s+(.*)$/.exec(t))) {
      flush();
      const tag = `h${m[1].length + 2}`;   // # → h3 … ### → h5: the page owns h1 and h2
      out.push(`<${tag}>${inline(esc(m[2]))}</${tag}>`);
    } else if (t.startsWith(">") && depth < MAX_QUOTE_DEPTH) block(quoteBlock(lines, i, depth));
    else if (t.includes("|")
             && (aligns = alignments(lines[i + 1] ?? "", cells(raw).length)) !== null) {
      block(tableBlock(lines, i, aligns));
    } else if ((m = /^[-*]\s+(.*)$/.exec(t))) item("ul", m[1]);
    else if ((m = /^(\d+)[.)]\s+(.*)$/.exec(t))) item("ol", m[2], parseInt(m[1], 10));
    else {
      if (list) flush();
      para.push(inline(esc(t)));
    }
  }
  if (fence) out.push(fenceBlock(fence, lang));   // unterminated
  flush();
  return out.join("");
}

/** Prose as blocks — a summary, a reply: a <div> of class `cls`. */
export function md(text, cls = "md") {
  const div = document.createElement("div");
  div.className = cls;
  div.innerHTML = mdToHtml(text);
  return div;
}

/** Prose as one run of inline text — a narration, a question: a <span> with a <br> per newline,
 *  so it sits in a row without forcing a block. */
export function mdInline(text) {
  const span = document.createElement("span");
  span.className = "mdi";
  span.innerHTML = String(text ?? "").split("\n").map((l) => inline(esc(l))).join("<br>");
  return span;
}

/** A model-written block as the ONE rendered line a table cell has room for: its first non-empty
 *  line, without a heading marker, or `fallback`. */
export function summaryLine(text, fallback = "") {
  const first = String(text ?? "").split("\n").find((l) => l.trim()) || "";
  return mdInline(first.trim().replace(/^#{1,6}\s+/, "") || fallback);
}

// The engine asks for a finish summary in two labelled parts, `**Process:**` and `**Work:**`
// (engine/actions/actionschema.py); a one-line slot is for the outcome, which is the second.
const WORK_LABEL = /^\s*\*\*Work:\*\*\s*/;

/** A finish summary in one line: its Work part where there is one, else its first line. */
export function outcomeLine(text, fallback = "") {
  const work = String(text ?? "").split("\n").find((l) => WORK_LABEL.test(l))
    ?.replace(WORK_LABEL, "").trim();
  return work ? mdInline(work) : summaryLine(text, fallback);
}
