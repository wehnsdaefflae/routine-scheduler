"""The instance's health stream (`.control/health-events.jsonl`): its vocabulary (`vocab`),
its one writer (`log`), its one parser (`stream`), the correction of superseded endings
(`correction`) and what the console reads off it (`reads`). It depends on `core` alone, so
every other package may file an event.
"""
