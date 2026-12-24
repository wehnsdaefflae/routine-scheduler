"""When a run starts: a cron's fire instants (`firetimes`), the global pause (`pause`), event
triggers and one-shots with the spools the daemon consumes (`triggers`, `schedule_once`, and
the one-shot's rows on the hook stream in `scheduleproj`), who will read a waiting answer
(`answer_pickup`), and the run gate that admits or skips an automatic fire (`gates`).
"""
