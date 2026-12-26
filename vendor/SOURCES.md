# Vendored third-party browser libraries

Third-party JavaScript the console serves but **never executes in its own origin**. Everything
under `vendor/` is served from the `/vendor` mount (`src/rsched/web/app.py`) and loaded only by a
sandboxed live-artifact frame (`static/components/files/live-frame.js`): `sandbox="allow-scripts"` with
no `allow-same-origin`, so the code runs in an opaque origin with no access to the console, its
bearer token or its storage. Nothing in `static/` imports any of it.

Each row is pinned by sha256. `tests/console/test_live_artifacts.py` recomputes every hash against the
bytes on disk and fails on a mismatch, so an unreviewed swap of a vendored file reds the gate.

To re-fetch a row, use the exact URL below and verify the hash before committing the bytes:

    curl -fsSL <url> -o vendor/<path>
    sha256sum vendor/<path>

| path | version | bytes | sha256 | url |
| --- | --- | --- | --- | --- |
| mermaid/mermaid.min.js | 11.4.1 | 2571900 | a43bc1afd446f9c4cc66ac5dd45d02e8d65e26fc5344ec0ef787f88d6ddb6f9e | https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js |
| vega/vega.min.js | 6.4.0 | 521123 | 8f6a3587cf8d4f42c7e08120e3eb05d067e746d554e39d2dcf52acc0bd5ba28f | https://cdn.jsdelivr.net/npm/vega@6.4.0/build/vega.min.js |
| vega/vega-lite.min.js | 6.5.0 | 257954 | 83e215e84e308ee8688fa6503ba0f1cf8a3c05c0d61df2841a0b92bf86809e00 | https://cdn.jsdelivr.net/npm/vega-lite@6.5.0/build/vega-lite.min.js |
| vega/vega-embed.min.js | 7.4.1 | 61328 | 502f227f8590bd16aec5e44fe269b3296a483d24397729e283897f097304a1cc | https://cdn.jsdelivr.net/npm/vega-embed@7.4.1/build/vega-embed.min.js |
| cytoscape/cytoscape.min.js | 3.35.0 | 442752 | 71fa9ebec21a7ca2c40cff6aacc30d1f6464e363662ad4b2c197e1adc770cd94 | https://cdn.jsdelivr.net/npm/cytoscape@3.35.0/dist/cytoscape.min.js |

## mermaid

Diagrams (`graph`, `sequenceDiagram`, `flowchart`, …) in a live artifact. The bundle is an
esbuild IIFE that ends in `globalThis.mermaid = globalThis.__esbuild_esm_mermaid.default;`, so the
frame loads it as a classic `<script src>` and reads `mermaid` off the frame's own global — no
module graph, no import map, and nothing for the console's own module loader to resolve.

MIT licensed (the bundle carries its own licence banner).

## vega (vega, vega-lite, vega-embed)

Charts in a live artifact: a ```live fence whose body is a Vega-Lite JSON spec (`"$schema"` naming
vega-lite, or a top-level `mark`) is compiled by vega-lite and drawn by vega through vega-embed,
as SVG, with the embed's action menu off. All three are UMD builds that set `vega`, `vegaLite` and
`vegaEmbed` on the frame's global, and the frame loads them in that order — vega-embed reads the
other two from the global. The trailing `sourceMappingURL` comments are upstream bytes, kept so
the hash stays the published one; the maps are not vendored and only a devtools session asks.

BSD-3-Clause licensed (each bundle names its own).

## cytoscape

Graphs with a computed layout: a ```live fence whose body is `{"elements": [...]}` — Cytoscape's
own element JSON, nodes and edges — with an optional `layout` (default `cose`) and `style`. UMD,
setting `cytoscape` on the frame's global. MIT licensed (the bundle carries its own licence banner).
