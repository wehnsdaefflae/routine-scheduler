// Syntax colours for code the console DISPLAYS, and the editor that shows them while one types. Each
// highlighter tokenizes into spans of textContent, so there is no HTML pathway and the source
// survives character for character.

import { el } from "/static/lib/util.js";

/** `src` as a fragment: each match of `tokens` in a span of the class `tokenClass(match)` names, or
 *  plain when it names none; everything between two matches as it is. */
function highlight(src, tokens, tokenClass) {
  const frag = document.createDocumentFragment();
  let last = 0;
  for (const m of src.matchAll(tokens)) {
    if (m.index > last) frag.append(src.slice(last, m.index));
    last = m.index + m[0].length;
    const cls = tokenClass(m);
    frag.append(cls ? el("span", { class: cls }, m[0]) : m[0]);
  }
  if (last < src.length) frag.append(src.slice(last));
  return frag;
}

const CONST = new Set(["True", "False", "None"]);
const KW = new Set(("and as assert async await break class continue def del elif else except "
  + "finally for from global if import in is lambda nonlocal not or pass raise return try "
  + "while with yield").split(" "));

// Order matters: a comment wins the rest of its line, a triple-quoted string wins over a
// single-quoted one, a string with its prefix over a bare word. An unterminated string runs to the
// end of its line or file, so code looks sane while it is being typed.
const TOK = new RegExp([
  "(#[^\\n]*)",                                                                    // 1 comment
  "([rRbBuUfF]{0,2}(?:'''[\\s\\S]*?(?:'''|$)|\"\"\"[\\s\\S]*?(?:\"\"\"|$)))",      // 2 triple string
  "([rRbBuUfF]{0,2}(?:'(?:\\\\.|[^'\\\\\\n])*'?|\"(?:\\\\.|[^\"\\\\\\n])*\"?))",   // 3 string
  "(@[\\w.]+)",                                                                    // 4 decorator
  "(\\b(?:0[xXoObB][\\da-fA-F_]+|\\d[\\d_]*(?:\\.[\\d_]*)?(?:[eE][+-]?\\d+)?[jJ]?)\\b)", // 5 number
  "([A-Za-z_]\\w*)",                                                               // 6 word
].join("|"), "g");

function highlightPython(src) {
  let naming = false;   // the word right after `def`/`class` is the defined name
  return highlight(src, TOK, ([, com, tstr, str, dec, num, word]) => {
    const named = naming;
    naming = word === "def" || word === "class";
    if (com) return "tok-com";
    if (tstr || str) return "tok-str";
    if (dec) return "tok-dec";
    if (num) return "tok-num";
    if (named) return "tok-def";
    if (CONST.has(word)) return "tok-const";
    return KW.has(word) ? "tok-kw" : null;
  });
}

// A KEY is a string with a colon after it, so the lookahead tells it apart; strings come first,
// because a brace or a digit inside one is neither punctuation nor a number.
const JSON_TOK = new RegExp([
  "(\"(?:\\\\.|[^\"\\\\])*\"(?=\\s*:))",                       // 1 key
  "(\"(?:\\\\.|[^\"\\\\])*\")",                                // 2 string
  "(-?\\d+(?:\\.\\d+)?(?:[eE][+-]?\\d+)?)",                    // 3 number
  "(\\btrue\\b|\\bfalse\\b|\\bnull\\b)",                       // 4 literal
  "([{}\\[\\],:])",                                            // 5 punctuation
].join("|"), "g");

/** JSON text as highlighted nodes. */
export function highlightJson(src) {
  return highlight(String(src ?? ""), JSON_TOK, ([, key, str, num, lit, punc]) =>
    key ? "tok-key" : str ? "tok-str" : num ? "tok-num"
      : lit ? "tok-const" : punc ? "tok-punc" : null);
}

/** An editor with a textarea's `.value` contract, `{ node, value }`. For `lang` "python" a coloured
 *  <pre> lies under a transparent <textarea>, scrolled with it, so undo, selection and input methods
 *  stay the browser's own; for anything else it IS the textarea. */
export function codeEditor(content, { lang = null, minHeight = 360 } = {}) {
  const ta = el("textarea", { class: "code", spellcheck: "false",
    style: `min-height:${minHeight}px` });
  ta.value = content || "";
  if (lang !== "python") {
    return { node: ta, get value() { return ta.value; }, set value(v) { ta.value = v; } };
  }
  ta.setAttribute("wrap", "off");   // both layers must break lines identically: never wrap
  const code = el("code", {});
  const pre = el("pre", { class: "hl", "aria-hidden": "true" }, code);
  const paint = () => {
    // the newline keeps the pre from ending one line short of the textarea
    code.replaceChildren(highlightPython(ta.value), "\n");
  };
  const sync = () => { pre.scrollTop = ta.scrollTop; pre.scrollLeft = ta.scrollLeft; };
  ta.addEventListener("input", () => { paint(); sync(); });
  ta.addEventListener("scroll", sync);
  paint();
  return {
    node: el("div", { class: "code-editor" }, pre, ta),
    get value() { return ta.value; },
    set value(v) { ta.value = v; paint(); sync(); },
  };
}
