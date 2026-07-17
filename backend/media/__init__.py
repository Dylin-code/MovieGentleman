"""
Shared media layer for MovieGentleman.

Consolidates ffmpeg/ffprobe logic that was previously scattered across
``services/optimize_service.py``, ``services/video_integrity.py``,
``utils/video.py`` and ``routers/movies.py``.

Modules
-------
probe
    ``MediaInfo`` dataclass and ``probe_media`` — a single ffprobe call that
    reports container/codec/faststart information for a file.
runner
    Subprocess execution helpers (``run_command``) plus a process registry
    (``start_process`` / :class:`ProcessRegistry`) used later for cancellation.
ffmpeg
    Pure ffmpeg command builders (remux / transcode / thumbnail / preview)
    and binary resolution helpers.
integrity
    Output validation helpers migrated from ``services/video_integrity.py``.
policy
    Pure browser-compatibility / action-decision functions (design D7).
"""
