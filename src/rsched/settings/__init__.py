"""Changing a routine's configuration, short of the route that writes it: the settings
vocabulary (`fields`), the judge of a proposed value (`validate`), the settings patterns
(`patterns`), pending changes (`drafts`) and the recommender that proposes them
(`recommend`); the PATCH request models (`patchmodels`),
their per-field checks (`config_fields`) and what they become in the stored config
(`patch_merge`); a run's `config_patch` and its filing check (`configflow`, `config_bridge`,
`config_values`); and the changes that wait — an autonomous apply (`autoapply`), a held accept
(`pending_accepts`), a mid-run file edit (`pending_edits`).
"""
