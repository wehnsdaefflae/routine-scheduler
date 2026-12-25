"""The operator's two switches over the daemon as a whole: `pause` holds everything it would start
by itself, `restart` asks it to reload its code. Each writes a durable sentinel that the scheduler
reads on its next tick, `/api/status` reports both, and every call is idempotent.
"""
