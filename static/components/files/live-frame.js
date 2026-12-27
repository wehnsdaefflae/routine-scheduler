// LIVE ARTIFACTS: a diagram or a chart a run wrote, rendered inline in a frame that is not this
// console.
//
// The sandbox is the whole point. A frame carries `allow-scripts` and never `allow-same-origin`, so
// its document sits in an OPAQUE origin: its scripts run, and reach neither this console's DOM nor
// its token nor the API — nor its own `localStorage`, which THROWS there. That is what makes
// model-written script and a third-party renderer safe to run. An authored `.live.html` document
// also carries `allow-downloads`, so it can hand a reader's work back (docs/conversations.md). The
// renderers are VENDORED (vendor/SOURCES.md) and load only in here, from /vendor.
//
// Two forms, one frame:
//   a ```live fence in a reply   its body, drawn by the renderer it is for: a Vega-Lite spec, a graph
//                                (`{"elements": …}`, Cytoscape), or anything else as Mermaid source
//   artifacts/<name>.live.html   a self-contained document, which IS the frame's document
//
// A frame reports its height by postMessage and is sized to its content; one that reports a failure
// is replaced by a card with the reason and the source, so nothing is ever silently blank.

import { apiBlobUrl } from "/static/data/api.js";
import { el } from "/static/lib/util.js";

// The scripts each renderer needs, in load order: vega-embed reads the other two off the global.
const LIBS = {
  mermaid: ["/vendor/mermaid/mermaid.min.js"],
  "vega-lite": ["/vendor/vega/vega.min.js", "/vendor/vega/vega-lite.min.js",
                "/vendor/vega/vega-embed.min.js"],
  graph: ["/vendor/cytoscape/cytoscape.min.js"],
};
// The top-level keys only a Vega-Lite spec carries (a single view or a composition)
const VL_KEYS = ["mark", "layer", "hconcat", "vconcat", "concat", "facet", "repeat"];
const MIN_H = 40, MAX_H = 1400;

// The frame's own ground: its palette is the renderer's, so the console's theme does not reach in.
const FRAME_CSS = "html,body{margin:0;padding:6px;background:#fff;color:#111;"
  + "font:13px/1.5 system-ui,sans-serif;overflow:hidden}svg{max-width:100%;height:auto}";

// The document of a ```live frame. It carries no model text: the source arrives by postMessage once
// the frame is ready, so there is no escaping to get wrong.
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

// Appended to a `.live.html` document so it reports its height too, once its own scripts have run.
const SIZER = '<script>\n'
  + 'window.addEventListener("load", function () {\n'
  + '  parent.postMessage({ live: "size", h: document.body.scrollHeight }, "*");\n'
  + '});\n'
  + "<\/script>";

function errorCard(why, source) {
  return el("div", { class: "live-card live-error" },
    el("div", { class: "live-why" }, `⚠ live artifact not rendered — ${why}`),
    source ? el("pre", { class: "live-src" }, source) : null);
}

/** A sandboxed frame of `srcdoc` in its card. `onReady(frame)` runs when a boot document asks for its
 *  source; a failure the frame reports becomes the error card, showing `source`. `downloads` lets the
 *  document save a file it made: an authored artifact page may hand a reader's work back, while a
 *  fence — a spec drawn by a vendored renderer — has no work of theirs to return. */
function frameCard(srcdoc, source, onReady = null, { downloads = false } = {}) {
  // Without a referrer, the renderer's request does not even carry the console's address.
  const sandbox = downloads ? "allow-scripts allow-downloads" : "allow-scripts";
  const frame = el("iframe", { class: "live-frame", sandbox, srcdoc,
                               loading: "lazy", referrerpolicy: "no-referrer",
                               title: "live artifact" });
  const card = el("div", { class: "live-card" }, frame);
  function onMessage(ev) {
    // No teardown to forget: the listener goes at the first message after its frame left the page.
    if (!frame.isConnected) { window.removeEventListener("message", onMessage); return; }
    if (ev.source !== frame.contentWindow) return;
    const msg = ev.data || {};
    if (msg.live === "ready") onReady?.(frame);
    else if (msg.live === "size") {
      const h = Math.max(MIN_H, Math.min(MAX_H, Number(msg.h) || 0));
      frame.setAttribute("style", `height:${h}px`);
    } else if (msg.live === "error") {
      card.replaceChildren(errorCard(String(msg.why || "the frame reported a failure"), source));
    }
  }
  window.addEventListener("message", onMessage);
  return card;
}

/** Which renderer a fence body is for; "" for a JSON object that is neither a chart nor a graph, which
 *  is said rather than handed to Mermaid as text. */
function kindOf(source) {
  let spec;
  try { spec = JSON.parse(source); } catch { return "mermaid"; }
  if (!spec || typeof spec !== "object" || Array.isArray(spec)) return "mermaid";
  if (/vega-lite/.test(String(spec.$schema || "")) || VL_KEYS.some((k) => k in spec)) {
    return "vega-lite";
  }
  return "elements" in spec ? "graph" : "";
}

/** One ```live fence, drawn in its frame. */
function liveBlock(source) {
  const kind = kindOf(source);
  if (!kind) {
    return errorCard('a JSON body is a Vega-Lite spec (its "$schema" names vega-lite) or a '
      + 'graph ({"elements": [...]})', source);
  }
  return frameCard(BOOT, source, (frame) => frame.contentWindow.postMessage(
    { live: "render", kind, libs: LIBS[kind], source }, "*"));
}

/** A self-contained `.live.html` document in its frame; `source` is what an error card shows. It is a
 *  page of its own, opened by the reader, so it may save a file. */
export function liveDocument(html, source = "") {
  return frameCard(String(html) + SIZER, source, null, { downloads: true });
}

/** Replace every ```live fence of a rendered message body (md's `pre[data-lang="live"]`) with its
 *  frame. Returns the body. */
export function mountLiveBlocks(body) {
  for (const pre of [...body.querySelectorAll('pre[data-lang="live"]')]) {
    const source = (pre.querySelector("code") || pre).textContent;
    pre.replaceWith(liveBlock(source));
  }
  return body;
}

/** A `.live.html` artifact a run just wrote, rendered where the write landed. `fileUrl(rel)` is the
 *  mount's file route; the bytes are fetched here because a frame's request carries no auth header. */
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

/** Is this path a live artifact, rendered inline? */
export const isLiveArtifact = (path) => /\.live\.html$/.test(String(path || ""));
