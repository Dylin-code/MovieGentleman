"""
Video optimisation façade — the stable public surface of
:mod:`backend.services.optimize` (WP4 split; implementation lives in
``optimize/common.py``, ``optimize/remux.py``, ``optimize/transcode.py``,
``optimize/orchestrator.py`` and ``optimize/merge.py``).

Every historical name of the pre-split module is re-exported here, private
helpers included, so job handlers and tests keep one import point. This module
is also the **monkeypatch seam**: the package internals resolve cross-cutting
calls (``_resolve_binary``, ``probe_media``, ``_transcode_optimized``,
``_run_faststart_remux``, ``_run_transcode_attempt``, ``_probe_video_info``,
``_validate_generated_video``, ``detect_capabilities``, ``recycle_path``, ...)
through this module at call time (late binding), so
``monkeypatch.setattr(optimize_service, name, fake)`` intercepts internal call
sites exactly as it did when everything lived in one file.
"""

import logging

# --- external seams (historical top-level names, patchable on this module) ---
from backend.media.capabilities import detect_capabilities, transcode_variants  # noqa: F401
from backend.media.ffmpeg import (  # noqa: F401
    TRANSCODE_X264,
    build_faststart_remux_cmd,
    build_transcode_cmd,
)
from backend.media.integrity import probe_video_info, validate_video_output  # noqa: F401
from backend.media.policy import decide_action, is_browser_compatible, needs_downscale  # noqa: F401
from backend.media.probe import probe_media  # noqa: F401
from backend.media.runner import run_tracked  # noqa: F401
from backend.services.app_config import get_app_config  # noqa: F401
from backend.services.status_manager import StatusManager  # noqa: F401
from backend.utils.file_utils import recycle_path  # noqa: F401
from backend.utils.fs import remove_file_quietly  # noqa: F401
from backend.utils.paths import default_ssd_tmp_dir  # noqa: F401
from backend.utils.video import _resolve_binary  # noqa: F401

# --- package implementation ---
from backend.services.optimize import (  # noqa: F401
    DEFAULT_SSD_TMP_DIR,
    REQUEUE_FOR_X264,
    STOPPED_BY_USER,
    X264_FALLBACK_SEMAPHORE,
    _X264_ACQUIRE_POLL_SECONDS,
    StopChecker,
    _acquire_x264_slot,
    _decode_stderr,
    _faststart_encoder_ladder,
    _mark_movie_optimized,
    _mark_playable_ready,
    _optimize_movie_once,
    _optimize_via_transcode,
    _probe_video_info,
    _reprobe_web_ready,
    _requeue_signal,
    _run_faststart_remux,
    _run_nonmp4_faststart_transcode,
    _run_transcode_attempt,
    _set_movie_playability,
    _spawn,
    _stopped,
    _transcode_optimized,
    _transcode_to_staging,
    _validate_generated_video,
    faststart_merge_task,
    is_requeue_signal,
    requeue_reason,
)

logger = logging.getLogger("moviegentleman.optimize")

# Backward-compatible aliases for the pre-split private names.
_get_app_config = get_app_config
_remove_file_quietly = remove_file_quietly
