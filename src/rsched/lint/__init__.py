"""The deterministic checks behind `rsched lint` and the recipe half of `rsched validate`.

`library.lint_all` walks everything the library holds; `workflows` and `documents` judge one
document each, at the walk and at every write. `recipe` reads a routine's own `main.md` and
`stages/`. `toolnames` is the one check both halves share. Nothing here asks a model.
"""
