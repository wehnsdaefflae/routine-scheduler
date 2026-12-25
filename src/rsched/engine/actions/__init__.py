"""The action contract and everything between a model's reply and its effect.

A reply's actions are extracted, repaired where the transport or the model evidently meant
something else (`paramsalvage`, `kindaliases`, `fieldshapes`), then normalized and validated
against the flat schema (`schema/`, `kindsurface` for what one run is shown, and the per-kind
grammars `childfields`, `finishfields`, `sidefields`). A rejection is explained by `diagnosis`
and `retiredkinds` and remembered by `rejectionmemo`; an accepted action carries its
`eventmarks` (`writeform`) through the chain to its handler, and `pathecho` annotates the
observation it comes back with.
"""
