"""
Shared primitives of the optimize package: cancel/requeue sentinels, the global
x264 slot, the ffmpeg execution seam and probe/validation helpers.

Monkeypatch seam contract
-------------------------
The public face of this package is :mod:`backend.services.optimize_service`
(a thin façade re-exporting every historical name). Tests and callers
monkeypatch attributes **on that façade** (``optimize_service._resolve_binary``,
``optimize_service._transcode_optimized``, ...). To keep those patches
effective after the WP4 split, package-internal call sites resolve every
cross-cutting seam through :func:`_facade` at call time (late binding on the
façade module) instead of importing the function object directly.
"""

import logging
import subprocess
import threading
from typing import Callable, List, Optional, Tuple

from backend.media.integrity import probe_video_info
from backend.media.runner import run_tracked
from backend.utils.paths import default_ssd_tmp_dir

logger = logging.getLogger("moviegentleman.optimize")

DEFAULT_SSD_TMP_DIR = default_ssd_tmp_dir()

#: Global x264 concurrency gate (design D2/D8). Software encoding is CPU-bound;
#: allowing more than one at a time saturates the box and starves streaming /
#: preview. Every x264 encode in this process — the transcode ladder's terminal
#: fallback and the non-mp4 faststart transcode — must hold this single slot.
X264_FALLBACK_SEMAPHORE = threading.Semaphore(1)

#: Poll interval while waiting for the x264 slot so a cancel is still honoured
#: during the wait (the encode may be queued behind another x264 for a while).
_X264_ACQUIRE_POLL_SECONDS = 0.25

#: Sentinel detail returned when a cancel aborts an encode ladder / remux (F3).
#: Callers use it to distinguish "the user stopped this" from a real failure so
#: the movie is not marked ``failed`` — the cancel path owns the terminal state.
STOPPED_BY_USER = "Stopped by user"

#: Sentinel err *prefix* returned by the transcode / non-mp4 faststart ladder
#: when a GPU-pool job (NVENC available, not already a forced-x264 requeue) has
#: exhausted its NVENC variants: rather than occupy a scarce GPU slot with the
#: CPU-bound x264 fallback it asks the scheduler to requeue the job into the
#: ``CPU_HEAVY`` pool with ``force_x264`` set (F1). The NVENC failure summary
#: follows the marker so it can be surfaced as the requeue ``fallback_reason``.
REQUEUE_FOR_X264 = "Requeue for CPU x264"


def _facade():
    """Return the :mod:`backend.services.optimize_service` façade, late-bound.

    Imported lazily on every call so that ``monkeypatch.setattr`` on the façade
    module keeps intercepting internal seam calls (see module docstring).
    """
    from backend.services import optimize_service

    return optimize_service


def _requeue_signal(reason: str) -> str:
    """Build the ladder's requeue-err string, carrying the NVENC failure reason."""
    reason = (reason or "").strip()
    return f"{REQUEUE_FOR_X264}: {reason}" if reason else REQUEUE_FOR_X264


def is_requeue_signal(err: str) -> bool:
    """True when ``err`` is the ladder's 'requeue me into CPU_HEAVY' marker (F1)."""
    return isinstance(err, str) and err.startswith(REQUEUE_FOR_X264)


def requeue_reason(err: str) -> str:
    """Extract the NVENC failure summary from a requeue signal (empty if none)."""
    if not is_requeue_signal(err):
        return ""
    return err[len(REQUEUE_FOR_X264):].lstrip(": ").strip()


#: A cooperative cancel probe: called with no args, returns ``True`` when the
#: owning job has been cancelled. ``None`` means "never stop".
StopChecker = Optional[Callable[[], bool]]


def _stopped(stop_checker: "StopChecker") -> bool:
    """Return ``True`` when ``stop_checker`` reports the job was cancelled."""
    return bool(stop_checker is not None and stop_checker())


def _acquire_x264_slot(stop_checker: "StopChecker") -> bool:
    """Block until the global x264 slot is free, honouring cancel while waiting.

    Returns ``True`` once the slot is held (caller must release it), or ``False``
    if the job was cancelled before acquiring it (nothing to release then). The
    wait is a cancel-checked poll rather than a blind ``acquire()`` so a stop
    request lands even while queued behind another x264 encode (F3).
    """
    while True:
        if _stopped(stop_checker):
            return False
        if X264_FALLBACK_SEMAPHORE.acquire(timeout=_X264_ACQUIRE_POLL_SECONDS):
            return True


# ---------------------------------------------------------------------------
# ffmpeg execution seam (tracked when a job owns it, plain otherwise)
# ---------------------------------------------------------------------------

def _spawn(
    cmd: List[str],
    job_id: Optional[int] = None,
    *,
    text: bool = False,
    input_bytes: Optional[bytes] = None,
) -> "subprocess.CompletedProcess":
    """Run an ffmpeg command, tracked by ``job_id`` when the scheduler owns it.

    With a ``job_id`` the child is registered under that id so a cancel can
    terminate it (design D5). Without one the historical ``subprocess.run``
    call shapes are preserved verbatim so existing monkeypatched tests keep
    exercising the same code path.
    """
    if job_id is not None:
        return run_tracked(cmd, str(job_id), input_bytes=input_bytes)
    if text:
        return subprocess.run(cmd, capture_output=True, text=True)
    if input_bytes is not None:
        return subprocess.run(cmd, input=input_bytes, capture_output=True)
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def _decode_stderr(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="ignore")
    return value


# ---------------------------------------------------------------------------
# Probe / validation helpers (façade seams: tests monkeypatch these by name)
# ---------------------------------------------------------------------------

def _validate_generated_video(out_path: str, source_info: Optional[dict]) -> Tuple[bool, str]:
    try:
        ffprobe_bin = _facade()._resolve_binary("FFPROBE_BIN", "ffprobe")
    except FileNotFoundError:
        return False, "ffprobe not found"
    return _facade().validate_video_output(out_path, ffprobe_bin, source_info)


def _probe_video_info(path: str) -> dict:
    ffprobe_bin = _facade()._resolve_binary("FFPROBE_BIN", "ffprobe")
    return probe_video_info(path, ffprobe_bin)
