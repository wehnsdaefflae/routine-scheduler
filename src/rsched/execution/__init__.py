"""Running code for a run. `process` is the one seam every jailed command passes through and
`childenv` the environment it is given; `utils_run` runs a library util, `scripts` a routine's
own script (on the interpreter `scriptenv` picks), `shellrun` one shell command, and
`utils_stage` installs a util candidate only once its selftest is green.
"""
