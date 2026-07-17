"""
Persistent job scheduling core (design D1–D6).

The queue is stored in the SQLite ``job`` table so it survives restarts; an
in-process :class:`~backend.jobs.scheduler.JobScheduler` (a single dispatcher
thread plus worker threads) picks jobs by priority and runs them under
per-class resource pools.

Modules
-------
models
    ``Job`` SQLModel table plus the string enums (state / type / resource
    class) and the priority constants.
queue
    Enqueue (with D4 dedupe), batch expansion, cancellation and query helpers.
context
    ``JobContext`` passed to handlers and the ``JobExecutionError`` they raise
    to signal a business-level failure.
handlers
    Adapters that wrap the existing optimize / faststart / thumbnail logic as
    job handlers, routing ffmpeg through the cancellable process registry.
scheduler
    The dispatcher / worker engine, resource pools, cancellation and
    start-up recovery.
"""
