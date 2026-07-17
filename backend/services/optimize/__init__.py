"""
Video optimisation package (WP4 T4.1/T4.5 split of ``optimize_service.py``).

Modules:

* :mod:`~backend.services.optimize.common` — sentinels, the global x264 slot,
  ffmpeg execution seam, probe/validation helpers.
* :mod:`~backend.services.optimize.remux` — faststart remux + the non-mp4 →
  mp4 faststart transcode ladder.
* :mod:`~backend.services.optimize.transcode` — the caps-driven transcode
  ladder with requeue-for-CPU (F1) and cancel (F3) semantics.
* :mod:`~backend.services.optimize.orchestrator` — the single-movie
  ``_optimize_movie_once`` state machine and playability write-back (F4).
* :mod:`~backend.services.optimize.merge` — the ``faststart_merge`` file
  integration task (StatusManager-based, not a transcode).

Consumers should keep importing :mod:`backend.services.optimize_service` — it
re-exports everything below and is the module tests monkeypatch (the package
internals late-bind their seams through it; see ``common._facade``).
"""

from backend.services.optimize.common import (  # noqa: F401
    DEFAULT_SSD_TMP_DIR,
    REQUEUE_FOR_X264,
    STOPPED_BY_USER,
    X264_FALLBACK_SEMAPHORE,
    _X264_ACQUIRE_POLL_SECONDS,
    StopChecker,
    _acquire_x264_slot,
    _decode_stderr,
    _probe_video_info,
    _requeue_signal,
    _spawn,
    _stopped,
    _validate_generated_video,
    is_requeue_signal,
    requeue_reason,
)
from backend.services.optimize.remux import (  # noqa: F401
    _faststart_encoder_ladder,
    _run_faststart_remux,
    _run_nonmp4_faststart_transcode,
)
from backend.services.optimize.transcode import (  # noqa: F401
    _run_transcode_attempt,
    _transcode_optimized,
)
from backend.services.optimize.orchestrator import (  # noqa: F401
    _mark_movie_optimized,
    _mark_playable_ready,
    _optimize_movie_once,
    _optimize_via_transcode,
    _reprobe_web_ready,
    _set_movie_playability,
    _transcode_to_staging,
)
from backend.services.optimize.merge import faststart_merge_task  # noqa: F401
