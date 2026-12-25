// The Basic Catalog's fourteen functions, and what a `@checks` list comes to. An agent never sends code:
// it NAMES a function, so this table is the whole of what `{"@call": …}` can do. Pure — values in, values
// out — apart from `openUrl`, which refuses to run without a user's gesture.
//
//   required · regex · length · numeric · email                            → a ValidationResult
//   formatString · formatNumber · formatCurrency · formatDate · pluralize  → text
//   and · or · not                                                         → a boolean

import { A2uiExpressionError, dialectRegex, evaluate, expressions } from "./expr.js";
import { asBool, asText } from "./surface.js";

//: The spec's ValidationResult. `asBool` reads its `valid`, so one property type carries both a check
//: rule and a plain condition.
const ok = () => ({ valid: true });
const bad = (message) => ({ valid: false, message, severity: "error" });

//: `formatDate`'s pattern tokens, longest first so `yyyy` is never read as two `yy`. Local time: a
//: surface is drawn for the person in front of it.
const DATE_TOKENS = [
  ["yyyy", (d) => String(d.getFullYear()).padStart(4, "0")],
  ["yy", (d) => String(d.getFullYear() % 100).padStart(2, "0")],
  ["MM", (d) => String(d.getMonth() + 1).padStart(2, "0")],
  ["dd", (d) => String(d.getDate()).padStart(2, "0")],
  ["HH", (d) => String(d.getHours()).padStart(2, "0")],
  ["mm", (d) => String(d.getMinutes()).padStart(2, "0")],
  ["ss", (d) => String(d.getSeconds()).padStart(2, "0")],
];

const given = (bound) => bound !== undefined && bound !== null;

//: `value` as a number in the viewer's locale, "" when it is none.
function localNumber(value, { decimals, grouping }, style = {}) {
  const n = Number(value);
  if (Number.isNaN(n)) return "";
  return n.toLocaleString(undefined, {
    ...style,
    minimumFractionDigits: decimals ?? undefined,
    maximumFractionDigits: decimals ?? undefined,
    useGrouping: grouping ?? true,
  });
}

//: Each function takes its resolved `args` and the evaluation `context`: the data model, the scope,
//: whether a gesture is behind the call, and a `call` back into this table.
const BASIC_FUNCTIONS = {
  required: ({ value }) => {
    const empty = !given(value) || value === "" || (Array.isArray(value) && value.length === 0);
    return empty ? bad("required") : ok();
  },

  // A value too long to match is an invalid FIELD, never a broken surface.
  regex: ({ value, pattern }) => {
    const text = asText(value);
    if ([...text].length > 4096) return bad("too long to match");
    return dialectRegex(pattern).test(text) ? ok() : bad("does not match");
  },

  length: ({ value, min, max }) => {
    const n = [...asText(value)].length;
    if (given(min) && n < Number(min)) return bad(`shorter than ${min}`);
    if (given(max) && n > Number(max)) return bad(`longer than ${max}`);
    return ok();
  },

  numeric: ({ value, min, max }) => {
    const n = Number(value);
    if (value === "" || !given(value) || Number.isNaN(n)) return bad("not a number");
    if (given(min) && n < Number(min)) return bad(`below ${min}`);
    if (given(max) && n > Number(max)) return bad(`above ${max}`);
    return ok();
  },

  // The shape a person mistypes — one @, a dotted domain, no spaces — never RFC 5322.
  email: ({ value }) => (/^[^\s@]+@[^\s@.]+(\.[^\s@.]+)+$/u.test(asText(value))
    ? ok() : bad("not an email address")),

  formatString: ({ value }, context) => expressions(asText(value))
    .map((part) => ("text" in part ? part.text : asText(evaluate(part.expression, context))))
    .join(""),

  formatNumber: ({ value, ...options }) => localNumber(value, options),

  formatCurrency: ({ value, currency, ...options }) => localNumber(value, options,
    { style: "currency", currency: String(currency) }),

  formatDate: ({ value, format }) => {
    const when = typeof value === "number" ? new Date(value) : new Date(asText(value));
    if (Number.isNaN(when.getTime())) return "";
    let out = String(format);
    for (const [token, render] of DATE_TOKENS) out = out.split(token).join(render(when));
    return out;
  },

  // By CLDR category; `other` is the fallback every locale has, which is why the catalog requires it.
  pluralize: (args) => {
    const n = Number(args.value);
    const category = Number.isNaN(n) ? "other" : new Intl.PluralRules(undefined).select(n);
    return asText(args[category] ?? args.other);
  },

  openUrl: ({ url }, context) => {
    if (!context.activated) {
      throw new A2uiExpressionError(
        "openUrl requires user activation: it may not run from a binding or a check rule");
    }
    context.openUrl(asText(url));
    return undefined;
  },

  and: ({ values }) => (Array.isArray(values) ? values.every((v) => asBool(v)) : asBool(values)),
  or: ({ values }) => (Array.isArray(values) ? values.some((v) => asBool(v)) : asBool(values)),
  not: ({ value }) => !asBool(value),
};

//: Call `name` with `args` in `context`. An unknown name is an expression error, never `undefined`: a
//: surface drawn from a function the renderer lacks is one the agent cannot reason about.
export function callBasicFunction(name, args, context = {}) {
  if (!Object.hasOwn(BASIC_FUNCTIONS, name)) {
    throw new A2uiExpressionError(`no function "${name}" in the basic catalog`);
  }
  const full = {
    model: context.model ?? {},
    scope: context.scope ?? "",
    activated: Boolean(context.activated),
    openUrl: context.openUrl ?? ((url) => window.open(url, "_blank", "noopener")),
  };
  full.call = (inner, innerArgs) => callBasicFunction(inner, innerArgs, full);
  return BASIC_FUNCTIONS[name](args ?? {}, full);
}

//: A `@checks` list as one ValidationResult: that of the first failing rule. The function's own message
//: wins and the rule's is the fallback, in the spec's order; a plain false condition has only the rule's.
export function evaluateChecks(checks, resolve) {
  for (const rule of checks ?? []) {
    const outcome = resolve(rule.condition);
    if (outcome && typeof outcome === "object" && typeof outcome.valid === "boolean") {
      if (!outcome.valid) {
        return {
          valid: false,
          message: outcome.message ?? rule.message ?? "invalid",
          severity: outcome.severity ?? "error",
        };
      }
      continue;
    }
    if (!asBool(outcome)) return bad(rule.message ?? "invalid");
  }
  return ok();
}
