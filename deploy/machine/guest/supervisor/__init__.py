"""The guest's root supervisor: logs users in and out, runs their commands and their screens.

`__main__` listens, `server` answers requests, `users` holds who is logged in. Whatever needs root
or the kernel goes through `system.System`, so everything above it runs in a test as a plain
process.
"""
