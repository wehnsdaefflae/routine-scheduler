"""Read models: views derived on demand from the stores on disk, which stay the only truth.

Nothing here writes a store it reads. A view may be cached only behind its sources' fingerprint
(`core.memo`), so dropping every cache loses nothing. Two files are written beside the view they
serve: the summaries' read watermark (`items.summaries`) and the per-util snapshot
(`stats.util_calls`).
"""
