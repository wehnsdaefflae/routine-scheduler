// The two members of the Basic Catalog's function library that have a GRAMMAR: the regex dialect and
// `formatString`'s `${…}` interpolation. The functions themselves are the table in functions.js.

import { resolveInScope } from "./surface.js";

//: A local evaluation the protocol forbids or cannot perform. `code` is the spec's own name for it.
export class A2uiExpressionError extends Error {
  constructor(message) {
    super(message);
    this.name = "A2uiExpressionError";
    this.code = "EXPRESSION_ERROR";
  }
}

// ---- the regex dialect ------------------------------------------------------------------------

//: What the dialect forbids, matched on the pattern's SOURCE. `RegExp` would accept most of these: the
//: refusal keeps a pattern portable between renderers, so a pattern that merely compiles is not enough.
const FORBIDDEN = [
  [/\\[1-9]/, "backreferences"],
  [/\\k</, "named backreferences"],
  [/\(\?<[=!]/, "lookbehind"],
  [/\(\?</, "named groups"],
  [/\\[pP]\{/, "unicode property escapes"],
  [/\\c[A-Za-z]/, "control escapes"],
  [/\\0\d/, "legacy octal escapes"],
  [/\(\?[a-zA-Z]+[:)]/, "inline flags"],
];

//: The literal character a branch opens with, as a set; empty for a class or a group. It errs in one
//: direction: branches are never CLAIMED to overlap unless they plainly do.
function firstChars(branch) {
  const text = branch.replace(/^\((\?:)?/, "");
  const first = text[0];
  if (!first || "[(.\\*+?{|".includes(first)) return new Set();
  return new Set([first]);
}

//: Why a pattern could match in super-linear time, or "": the spec's four static rules, each about a
//: quantifier entered repeatedly over text another quantifier can already consume.
function unsafeReason(pattern) {
  if ([...pattern].length > 256) return "longer than 256 code points";
  // Rule 2: a counted quantifier above 1 applied to a group holding an unbounded one.
  const nested = /\((?:\?:)?[^()]*[*+][^()]*\)(?:\{(\d+),?(\d*)\}|[*+])/.exec(pattern);
  if (nested) {
    const upper = nested[2] === "" ? Number(nested[1] || 2) : Number(nested[2]);
    if (!nested[1] || upper > 1) return "a quantifier over an unbounded subexpression";
  }
  // Rule 3: an unbounded quantifier over an alternation whose branches share a first character.
  for (const group of pattern.match(/\((?:\?:)?[^()]*\|[^()]*\)[*+]/g) ?? []) {
    const branches = group.replace(/^\((?:\?:)?/, "").replace(/\)[*+]$/, "").split("|");
    for (let i = 0; i < branches.length; i += 1) {
      for (let j = i + 1; j < branches.length; j += 1) {
        for (const c of firstChars(branches[i])) {
          if (firstChars(branches[j]).has(c)) return "an alternation with overlapping branches";
        }
      }
    }
  }
  // Rule 4: two adjacent unbounded atoms over overlapping character sets (`\w+\w+`, `a*a*`).
  const adjacent = /(\\?.|\[[^\]]*\])[*+](\\?.|\[[^\]]*\])[*+]/.exec(pattern);
  if (adjacent && adjacent[1] === adjacent[2]) return "two adjacent unbounded quantifiers";
  return "";
}

//: A pattern of the dialect as a `RegExp` (Unicode mode, no other flag), or an expression error saying
//: why it is refused.
export function dialectRegex(pattern) {
  const source = String(pattern ?? "");
  for (const [probe, what] of FORBIDDEN) {
    if (probe.test(source)) throw new A2uiExpressionError(`regex: ${what} are not in the dialect`);
  }
  const unsafe = unsafeReason(source);
  if (unsafe) throw new A2uiExpressionError(`regex: rejected — ${unsafe}`);
  try {
    return new RegExp(source, "u");
  } catch (error) {
    throw new A2uiExpressionError(`regex: ${error.message}`);
  }
}

// ---- formatString's interpolation grammar -----------------------------------------------------

//: A template as its literal `{text}` and `{expression}` parts, in order. Braces are counted, because an
//: expression may nest: `${upper(${now()})}` is one.
export function expressions(template) {
  const parts = [];
  let plain = "";
  for (let i = 0; i < template.length; i += 1) {
    if (template[i] === "$" && template[i + 1] === "{") {
      let depth = 1;
      let j = i + 2;
      for (; j < template.length && depth > 0; j += 1) {
        if (template[j] === "{") depth += 1;
        else if (template[j] === "}") depth -= 1;
      }
      if (depth === 0) {
        if (plain) parts.push({ text: plain });
        plain = "";
        parts.push({ expression: template.slice(i + 2, j - 1) });
        i = j - 1;
        continue;
      }
    }
    plain += template[i];
  }
  if (plain) parts.push({ text: plain });
  return parts;
}

//: A call's argument list, split on the commas outside quotes and nested expressions.
function splitArgs(text) {
  const out = [];
  let current = "";
  let depth = 0;
  let quote = "";
  for (const c of text) {
    if (quote) {
      current += c;
      if (c === quote) quote = "";
      continue;
    }
    if (c === "'" || c === '"') { quote = c; current += c; continue; }
    if (c === "{") depth += 1;
    if (c === "}") depth -= 1;
    if (c === "," && depth === 0) { out.push(current); current = ""; continue; }
    current += c;
  }
  if (current.trim()) out.push(current);
  return out;
}

//: An argument's value: a nested expression, a quoted string, a number, a boolean, or a pointer.
function literal(raw, context) {
  if (raw.startsWith("${") && raw.endsWith("}")) return evaluate(raw.slice(2, -1), context);
  if ((raw.startsWith("'") && raw.endsWith("'")) || (raw.startsWith('"') && raw.endsWith('"'))) {
    return raw.slice(1, -1);
  }
  if (/^-?\d+(\.\d+)?$/.test(raw)) return Number(raw);
  if (raw === "true" || raw === "false") return raw === "true";
  return resolveInScope(context.model, raw, context.scope);
}

//: What one `${…}` body is worth: a JSON Pointer, or a call recognised by its parentheses. The call goes
//: back through `context.call`, so the catalog decides what a name means.
export function evaluate(body, context) {
  const text = body.trim();
  const call = /^([A-Za-z@][\w.]*)\((.*)\)$/s.exec(text);
  if (!call) return resolveInScope(context.model, text, context.scope);
  const [, name, rawArgs] = call;
  const args = {};
  let positional = 0;
  for (const piece of splitArgs(rawArgs)) {
    const named = /^\s*([A-Za-z_]\w*)\s*:([\s\S]*)$/.exec(piece);
    const key = named ? named[1] : String(positional++);
    const raw = (named ? named[2] : piece).trim();
    args[key] = literal(raw, context);
  }
  return context.call(name, args);
}
