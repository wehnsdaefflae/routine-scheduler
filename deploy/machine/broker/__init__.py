"""The broker of the instance's one virtual machine, run inside the `machine` container.

It starts the machine when somebody needs it and suspends it when nobody does (`lifecycle`), logs
each routine's own user in and out (`sessions`), and carries commands and screens between their
callers and the guest (`server`, `calls`, `screens`). `deploy/machine/PROTOCOL.md` is the contract
with everything outside. Standard library only: the container has no `rsched` install.
"""
