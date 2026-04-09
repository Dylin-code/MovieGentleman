"""
Centralised in-memory status tracking for all background operations.

Replaces the 11+ global status dicts that were scattered across movies.py.
Each operation type gets its own OperationStatus instance managed by the
StatusManager singleton.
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
        # -- batch thumbnail generation ---
        self.generation = OperationStatus()

        # -- per-movie thumbnail ---
        self.thumbnail_items: Dict[int, dict] = {}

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

        # -- per-movie faststart ---
        self.faststart_items: Dict[int, dict] = {}

        # -- batch faststart ---
        self.faststart_batch = OperationStatus(
            processed=0, skipped=0, last_error="",
        )

        # -- faststart merge ---
        self.faststart_merge = OperationStatus(
            processed=0, skipped=0, failed=0, last_error="",
        )

        # -- per-movie optimize ---
        self.optimize_items: Dict[int, dict] = {}

        # -- batch optimize ---
        self.optimize_batch = OperationStatus(
            processed=0, skipped=0, failed=0, action=None,
            tasks={}, last_error="",
        )

    # -- singleton access -----------------------------------------------

    @classmethod
    def get(cls) -> "StatusManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
