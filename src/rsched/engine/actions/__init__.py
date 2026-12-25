"""The action contract and everything between a model's reply and its effect.

A reply's actions are extracted, repaired where the transport or the model evidently meant
something else (`paramsalvage`, `kindaliases`, `fieldshapes`), then judged against the flat schema
(`actionschema`, `schema/`; `kindsurface` for what one run is shown) and the per-kind rules
(`validate`, with `childfields`, `finishfields`, `sidefields`). A rejection is explained by
`diagnosis` and `retiredkinds` and remembered by `rejectionmemo`; an accepted action carries its
`eventmarks` (`writeform`) through the `chain` to its handler (`route`), and `pathecho` annotates
the observation it comes back with.
"""
