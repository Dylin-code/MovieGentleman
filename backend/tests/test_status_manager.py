from backend.services.status_manager import OperationStatus, StatusManager


def test_operation_status_lifecycle():
    s = OperationStatus()
    assert s.is_running is False
    assert s.details == "Idle"

    s.start()
    assert s.is_running is True
    assert s.details == "Starting..."
    assert s.stop_requested is False

    s.current = 5
    s.total = 10
    s.details = "Working..."

    d = s.to_dict()
    assert d["is_running"] is True
    assert d["current"] == 5
    assert d["total"] == 10

    s.request_stop()
    assert s.stop_requested is True
    assert s.details == "Stopping..."

    s.finish("Done")
    assert s.is_running is False
    # stop_requested was set, so details should stay as "Stopping..." (finish only sets if not stopped)
    # Actually our finish sets details only if not stop_requested
    assert s.details == "Stopping..."


def test_operation_status_finish_without_stop():
    s = OperationStatus()
    s.start()
    s.finish("All done")
    assert s.is_running is False
    assert s.details == "All done"


def test_operation_status_extra_fields():
    s = OperationStatus(processed=0, failed=0, last_error="")
    assert s.processed == 0
    assert s.failed == 0

    s.start(processed=0, failed=0)
    s.processed = 5
    d = s.to_dict()
    assert d["processed"] == 5


def test_status_manager_singleton():
    sm1 = StatusManager.get()
    sm2 = StatusManager.get()
    assert sm1 is sm2


def test_status_manager_has_all_statuses():
    sm = StatusManager.get()
    assert hasattr(sm, "auto_tag")
    assert hasattr(sm, "auto_actress")
    assert hasattr(sm, "faststart_merge")
    assert isinstance(sm.auto_tag_items, dict)
    assert isinstance(sm.auto_actress_items, dict)


def test_status_manager_job_queue_migrated_statuses_removed():
    """T4.3: statuses that migrated to the job table (read via jobs.compat)
    must no longer exist on the in-memory singleton."""
    sm = StatusManager.get()
    for legacy in (
        "generation",
        "thumbnail_items",
        "faststart_items",
        "faststart_batch",
        "optimize_items",
        "optimize_batch",
    ):
        assert not hasattr(sm, legacy)
