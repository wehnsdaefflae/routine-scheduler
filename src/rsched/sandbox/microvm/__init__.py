"""One selected util call in a micro-VM guest. `microvm` composes the guest from the call's jail
and decides fallback; `launch` (host side) and `guest` (inside) are stdlib-only scripts run by
path, whose exit code and file order are the protocol between them.
"""
