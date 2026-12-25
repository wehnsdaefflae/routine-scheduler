// LIVE ARTIFACTS — a diagram or chart a run wrote, rendered INLINE in the chat inside a frame
// that is not this console. The operator's decision: "the operator wants interactive charts and
// diagrams inside a conversation".
//
// THE WHOLE POINT IS THE SANDBOX. The frame carries `sandbox="allow-scripts"` and deliberately
// NOT `allow-same-origin`, so its document sits in an OPAQUE origin: its scripts run, and they
// can reach neither this console's DOM, nor its bearer token, nor its localStorage, nor the API
// (a fetch of /api/* from an opaque origin is a cross-origin request with no credentials and no
// CORS grant). That is what makes it safe to run model-written script and a third-party renderer
// at all. The renderer is VENDORED (vendor/SOURCES.md pins it by sha256) and served from its own
// /vendor path — never from /static, the tree this console loads in its own origin.
//
// Two forms, one frame:
//   a ```live fence in a reply   — its body is drawn in the frame by the renderer it is FOR: a
//                                  Vega-Lite JSON spec (charts), a graph JSON `{"elements": …}`
//                                  (Cytoscape, laid out), or anything else as Mermaid source
//   artifacts/<name>.live.html   — a self-contained document, which IS the frame's document
//
// The frame reports its own height by postMessage and the host sizes it to its content; a frame
// that reports a failure instead — a diagram that does not parse, a vendored library that is not
// there — is replaced by an error card showing the source, so nothing ever renders as if a
// library were present when it is not.

import { apiBlobUrl } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

//: the vendored renderers of a ```live fence by kind, served from the /vendor mount (web/app.py)
//: and loaded in order — vega-embed reads vega and vega-lite off the frame's global
const LIBS = {
  mermaid: ["/vendor/mermaid/mermaid.min.js"],
  "vega-lite": ["/vendor/vega/vega.min.js", "/vendor/vega/vega-lite.min.js",
                "/vendor/vega/vega-embed.min.js"],
  graph: ["/vendor/cytoscape/cytoscape.min.js"],
};
//: the top-level keys only a Vega-Lite spec carries (a single view or a composition)
const VL_KEYS = ["mark", "layer", "hconcat", "vconcat", "concat", "facet", "repeat"];
const MIN_H = 40, MAX_H = 1400;

// The frame's own ground, written INSIDE the frame rather than in a console stylesheet: the
// document is not ours to theme (a diagram's palette comes from the renderer), the same reason
// views.css lets `.art-frame` keep a white ground of its own.
const FRAME_CSS = "html,body{margin:0;padding:6px;background:#fff;color:#111;"
  + "font:13px/1.5 system-ui,sans-serif;overflow:hidden}svg{max-width:100%;height:auto}";

// The boot document of a ```live frame. It carries NO model text at all — the source arrives by
// postMessage once the frame says it is ready, so there is no escaping question to get wrong.
const BOOT = `<!doctype html><meta charset="utf-8"><style>${FRAME_CSS}</style>`
  + '<body><div id="o"></div><script>\n'
  + 'var send = function (m) { parent.postMessage(m, "*"); };\n'
  + 'var size = function () { send({ live: "size", h: document.body.scrollHeight }); };\n'
  + 'var fail = function (why) { send({ live: "error", why: String(why) }); };\n'
  + 'var GLOBAL = { mermaid: "mermaid", "vega-lite": "vegaEmbed", graph: "cytoscape" };\n'
  + 'var draw = {\n'
  + '  mermaid: function (src, o) {\n'
  + '    window.mermaid.initialize({ startOnLoad: false, securityLevel: "strict" });\n'
  + '    return window.mermaid.render("live-svg", src).then(function (out) {\n'
  + '      o.innerHTML = out.svg; });\n'
  + '  },\n'
  + '  "vega-lite": function (src, o) {\n'
  + '    return window.vegaEmbed(o, JSON.parse(src), { actions: false, renderer: "svg" });\n'
  + '  },\n'
  + '  graph: function (src, o) {\n'
  + '    var g = JSON.parse(src);\n'
  + '    o.style.height = (Number(g.height) || 360) + "px";\n'
  + '    window.cytoscape({ container: o, elements: g.elements, layout: g.layout || { name: "cose" },\n'
  + '      style: g.style || [{ selector: "node", style: { label: "data(id)", "font-size": 11 } },\n'
  + '        { selector: "node[label]", style: { label: "data(label)" } },\n'
  + '        { selector: "edge", style: { width: 1.5, "curve-style": "bezier",\n'
  + '          "target-arrow-shape": "triangle" } }] });\n'
  + '  }\n'
  + '};\n'
  + 'var load = function (libs, done) {\n'
  + '  if (!libs.length) return done();\n'
  + '  var s = document.createElement("script");\n'
  + '  s.src = libs[0];\n'
  + '  s.onload = function () { load(libs.slice(1), done); };\n'
  + '  s.onerror = function () { fail("the vendored library is not served: " + libs[0]); };\n'
  + '  document.head.appendChild(s);\n'
  + '};\n'
  + 'window.addEventListener("message", function (ev) {\n'
  + '  var d = ev.data || {};\n'
  + '  if (d.live !== "render") return;\n'
  + '  load(d.libs || [], function () {\n'
  + '    if (!window[GLOBAL[d.kind]]) return fail("the vendored library exposed no renderer");\n'
  + '    try {\n'
  + '      Promise.resolve(draw[d.kind](d.source, document.getElementById("o")))\n'
  + '        .then(size).catch(function (e) { fail((e && e.message) || e); });\n'
  + '    } catch (e) { fail((e && e.message) || e); }\n'
  + '  });\n'
  + '});\n'
  + 'send({ live: "ready" });\n'
  + "<\/script>";

// Appended to a self-contained `.live.html` document so it, too, can be sized to its content.
// The document's own scripts have already run by `load`; this only measures.
const SIZER = '<script>\n'
  + 'window.addEventListener("load", function () {\n'
  + '  parent.postMessage({ live: "size", h: document.body.scrollHeight }, "*");\n'
  + '});\n'
  + "<\/script>";

//: live frames on the page, so ONE window listener serves them all. A frame whose node has left
//: the document is dropped on the next message — no teardown hook to forget.
const FRAMES = new Set();

function onMessage(ev) {
  for (const f of [...FRAMES]) {
    if (!f.frame.isConnected) { FRAMES.delete(f); continue; }
    if (ev.source !== f.frame.contentWindow) continue;
    const msg = ev.data || {};
    if (msg.live === "ready" && f.ready) f.ready();
    else if (msg.live === "size") {
      const h = Math.max(MIN_H, Math.min(MAX_H, Number(msg.h) || 0));
      f.frame.setAttribute("style", `height:${h}px`);
    } else if (msg.live === "error") f.failed(String(msg.why || "the frame reported a failure"));
  }
}
window.addEventListener("message", onMessage);

// What a reader sees when a live artifact cannot be drawn: the reason, and the source itself, so
// the artifact is never silently blank and the run can be told what to fix.
function errorCard(why, source) {
  return el("div", { class: "live-card live-error" },
    el("div", { class: "live-why" }, `⚠ live artifact not rendered — ${why}`),
    source ? el("pre", { class: "live-src" }, source) : null);
}

function frameNode(srcdoc) {
  // `sandbox` WITHOUT allow-same-origin is the security property of this whole module. The
  // referrer policy keeps even the console's URL out of the vendored library's request.
  return el("iframe", { class: "live-frame", sandbox: "allow-scripts", srcdoc,
                        loading: "lazy", referrerpolicy: "no-referrer",
                        title: "live artifact" });
}

function hosted(frame, source) {
  const card = el("div", { class: "live-card" }, frame);
  const entry = { frame, failed: (why) => card.replaceChildren(errorCard(why, source)) };
  FRAMES.add(entry);
  return { card, entry };
}

// Which renderer a fence body is for. A JSON object is a Vega-Lite spec (its `$schema` names
// vega-lite, or it carries a view or composition key) or a graph (`elements`); a JSON object that
// is neither is named as such rather than handed to Mermaid as text. Anything else is Mermaid.
function kindOf(source) {
  let spec;
  try { spec = JSON.parse(source); } catch { return "mermaid"; }
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) return "mermaid";
  if (/vega-lite/.test(String(spec.$schema || "")) || VL_KEYS.some((k) => k in spec)) {
    return "vega-lite";
  }
  return "elements" in spec ? "graph" : "";
}

/** ONE ```live fence as a sandboxed frame: the fence body drawn by its vendored renderer. */
function liveBlock(source) {
  const kind = kindOf(source);
  if (!kind) {
    return errorCard('a JSON body is a Vega-Lite spec (its "$schema" names vega-lite) or a '
      + 'graph ({"elements": [...]})', source);
  }
  const frame = frameNode(BOOT);
  const { card, entry } = hosted(frame, source);
  entry.ready = () => frame.contentWindow?.postMessage(
    { live: "render", kind, libs: LIBS[kind], source }, "*");
  return card;
}

/**
 * A self-contained `.live.html` document as a sandboxed frame, sized to its content — the
 * chat's inline card and the artifacts panel's full view are this one renderer.
 */
export function liveDocument(html, source = "") {
  const frame = frameNode(String(html) + SIZER);
  return hosted(frame, source).card;
}

/**
 * Replace every ```live fence md() rendered (a `pre[data-lang="live"]`) with its frame.
 * Called by the chat on a rendered message body — the host adds the call, not the renderer.
 */
export function mountLiveBlocks(body) {
  for (const pre of [...body.querySelectorAll('pre[data-lang="live"]')]) {
    const source = (pre.querySelector("code") || pre).textContent;
    pre.replaceWith(liveBlock(source));
  }
  return body;
}

/**
 * A `.live.html` artifact a run just wrote, rendered inline where the write landed.
 * `fileUrl(rel)` is the conversation's own file route; the bytes are fetched WITH the auth
 * header (a frame cannot carry one) and handed to the frame as its document.
 */
export function liveArtifactCard(rel, fileUrl) {
  const host = el("div", { class: "live-card live-pending" },
    el("div", { class: "live-why" }, `◴ ${rel.split("/").pop()}`));
  if (!fileUrl) return host;
  (async () => {
    let url = null;
    try {
      ({ url } = await apiBlobUrl(fileUrl(rel)));
      const text = await (await fetch(url)).text();
      host.classList.remove("live-pending");
      host.replaceChildren(liveDocument(text));
    } catch (err) {
      host.classList.remove("live-pending");
      host.replaceChildren(errorCard(`could not read ${rel}: ${err.message}`, ""));
    } finally {
      if (url) URL.revokeObjectURL(url);
    }
  })();
  return host;
}

/** True for a path the chat renders inline as a live artifact. */
export const isLiveArtifact = (path) => /\.live\.html$/.test(String(path || ""));
