"""
Centralised in-memory status tracking for the remaining background tasks.

T4.3 slimming: everything that moved to the persistent job queue in WP1
(thumbnail generation, optimize, faststart batches and their per-movie items)
was deleted here — those endpoints now read the job table through
:mod:`backend.jobs.compat`. What remains is **only** the status state still
written by live BackgroundTasks:

* ``auto_tag`` / ``auto_tag_items`` — the auto-tag enrichment task
* ``auto_actress`` / ``auto_actress_items`` — the auto-actress enrichment task
* ``faststart_merge`` — the faststart file-integration task (not a transcode)

Migrating these three to the job queue is future work; until then this
singleton stays as their in-memory status home.
"""

from typing import Any, Dict, Optional


class OperationStatus:
    """Mutable status container for a single long-running operation."""

    def __init__(self, **defaults: Any) -> None:
        self.is_running: bool = False
        self.total: int = 0
        self.current: int = 0
        self.details: str = "Idle"
        self.stop_requested: bool = False
        # Apply caller-provided defaults / extra fields.
        for k, v in defaults.items():
            setattr(self, k, v)

    # -- helpers --------------------------------------------------------

    def start(self, **overrides: Any) -> None:
        self.is_running = True
        self.details = "Starting..."
        self.current = 0
        self.total = 0
        self.stop_requested = False
        for k, v in overrides.items():
            setattr(self, k, v)

    def finish(self, details: str = "Completed") -> None:
        self.is_running = False
        if not self.stop_requested:
            self.details = details

    def request_stop(self) -> None:
        if self.is_running:
            self.stop_requested = True
            self.details = "Stopping..."

    def to_dict(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


class StatusManager:
    """
    Singleton that owns every OperationStatus used by the application.

    Access via ``StatusManager.get()`` — first call creates the instance.
    """

    _instance: Optional["StatusManager"] = None

    def __init__(self) -> None:
        # -- batch auto-tag ---
        self.auto_tag = OperationStatus()

        # -- per-movie auto-tag ---
        self.auto_tag_items: Dict[int, dict] = {}

        # -- batch auto-actress ---
        self.auto_actress = OperationStatus(
            filled=0, skipped=0, web_filled=0, face_filled=0, model_filled=0,
        )

        # -- per-movie auto-actress ---
        self.auto_actress_items: Dict[int, dict] = {}

        # -- faststart merge (file integration task) ---
        self.faststart_merge = OperationStatus(
            processed=0, skipped=0, failed=0, last_error="",
        )

    # -- singleton access -----------------------------------------------

    @classmethod
    def get(cls) -> "StatusManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
