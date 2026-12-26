"""The isolation a command runs in. `sandbox` holds a caller's policy and composes the Landlock
jail (`landlock`, the kernel binding and child wrapper); `ownseal` carves the routine's own
directory from `sealtable`, the one table of sealed paths, and `rootseal` a granted write root
that holds such a directory; `jailnotes` reports what the jail
withheld; `sandboxprofile` selects the calls that get a guest instead, which `microvm` runs.
"""
