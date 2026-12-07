# Vendored third-party browser libraries

Third-party JavaScript the console serves but **never executes in its own origin**. Everything
under `vendor/` is served from the `/vendor` mount (`src/rsched/web/app.py`) and loaded only by a
sandboxed live-artifact frame (`static/components/liveframe.js`): `sandbox="allow-scripts"` with
no `allow-same-origin`, so the code runs in an opaque origin with no access to the console, its
bearer token or its storage. Nothing in `static/` imports any of it.

Each row is pinned by sha256. `tests/test_live_artifacts.py` recomputes every hash against the
bytes on disk and fails on a mismatch, so an unreviewed swap of a vendored file reds the gate.

To re-fetch a row, use the exact URL below and verify the hash before committing the bytes:

    curl -fsSL <url> -o vendor/<path>
    sha256sum vendor/<path>

| path | version | bytes | sha256 | url |
| --- | --- | --- | --- | --- |
| mermaid/mermaid.min.js | 11.4.1 | 2571900 | a43bc1afd446f9c4cc66ac5dd45d02e8d65e26fc5344ec0ef787f88d6ddb6f9e | https://cdn.jsdelivr.net/npm/mermaid@11.4.1/dist/mermaid.min.js |

## mermaid

Diagrams (`graph`, `sequenceDiagram`, `flowchart`, …) in a live artifact. The bundle is an
esbuild IIFE that ends in `globalThis.mermaid = globalThis.__esbuild_esm_mermaid.default;`, so the
frame loads it as a classic `<script src>` and reads `mermaid` off the frame's own global — no
module graph, no import map, and nothing for the console's own module loader to resolve.

MIT licensed (the bundle carries its own licence banner).
