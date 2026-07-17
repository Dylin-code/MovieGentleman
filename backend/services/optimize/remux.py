"""
Faststart remux (mp4 stream-copy) and the non-mp4 → mp4 faststart transcode.

Cross-cutting seams (``_resolve_binary``, ``_probe_video_info``,
``_validate_generated_video``, ``detect_capabilities``, ``recycle_path``) are
resolved through the :func:`~backend.services.optimize.common._facade` module
at call time so monkeypatches on ``backend.services.optimize_service`` keep
working — see :mod:`backend.services.optimize.common`.
"""

import logging
import os
from typing import Optional, Tuple

from backend.media.capabilities import Capabilities
from backend.media.ffmpeg import build_faststart_remux_cmd
from backend.utils.fs import remove_file_quietly as _remove_file_quietly
from backend.services.optimize.common import (
    STOPPED_BY_USER,
    X264_FALLBACK_SEMAPHORE,
    StopChecker,
    _acquire_x264_slot,
    _decode_stderr,
    _facade,
    _requeue_signal,
    _spawn,
    _stopped,
    is_requeue_signal,
)

logger = logging.getLogger("moviegentleman.optimize")


def _faststart_encoder_ladder(caps: Capabilities) -> list:
    """Encoders to try for a non-mp4 → mp4 faststart transcode (design D8)."""
    if caps.has_nvenc:
        return ["h264_nvenc", "libx264"]
    return ["libx264"]


def _run_nonmp4_faststart_transcode(
    ffmpeg_exe: str,
    in_path: str,
    tmp_path: str,
    job_id: Optional[int],
    stop_checker: "StopChecker",
    *,
    force_x264: bool = False,
) -> Tuple[bool, str]:
    """Transcode a non-mp4 source into ``tmp_path`` (mp4) via the caps ladder.

    Encoder choice is explicit from detected capabilities (design D8) instead of
    guessing from ffmpeg's stderr: NVENC first when available, otherwise straight
    to libx264. The libx264 attempt holds the global x264 slot and logs the
    fallback reason; cancellation is honoured before/after each attempt and while
    waiting for the slot. Returns ``(ok, err)`` — ``err`` is
    :data:`STOPPED_BY_USER` on cancel.

    Pool routing (F1): a GPU-pool job (NVENC present, not already a forced-x264
    requeue) that fails NVENC does **not** run libx264 inline — it returns a
    requeue signal (:func:`is_requeue_signal`) so the scheduler moves it to the
    ``CPU_HEAVY`` pool. ``force_x264`` (set on that requeued run) pins the ladder
    to ``[libx264]`` and runs it inline; the loop cannot recur.
    """
    caps = _facade().detect_capabilities()
    encoders = ["libx264"] if force_x264 else _faststart_encoder_ladder(caps)
    requeue_instead_of_x264 = caps.has_nvenc and not force_x264
    stderr = ""
    for encoder in encoders:
        if _stopped(stop_checker):
            return False, STOPPED_BY_USER
        if encoder == "libx264" and requeue_instead_of_x264:
            # NVENC exhausted in the GPU pool — hand back to the scheduler rather
            # than burn the slot on a CPU encode (cancel already checked above).
            logger.warning(
                "event=transcode.requeue reason=nvenc_failed:%s out=%s",
                stderr[:200], os.path.basename(tmp_path),
            )
            return False, _requeue_signal(stderr)
        cmd = build_faststart_remux_cmd(
            ffmpeg_exe, in_path, tmp_path, source_is_mp4=False, encoder=encoder
        )
        if encoder == "libx264":
            reason = "nvenc_failed_requeued" if force_x264 else "nvenc_unavailable"
            logger.warning(
                "event=transcode.fallback reason=%s out=%s", reason, os.path.basename(tmp_path)
            )
            if not _acquire_x264_slot(stop_checker):
                return False, STOPPED_BY_USER
            try:
                result = _spawn(cmd, job_id, text=True)
            finally:
                X264_FALLBACK_SEMAPHORE.release()
        else:
            result = _spawn(cmd, job_id, text=True)
        if result.returncode == 0:
            return True, ""
        if _stopped(stop_checker):
            return False, STOPPED_BY_USER
        stderr = _decode_stderr(result.stderr).strip() or stderr
    return False, stderr


def _run_faststart_remux(
    in_path: str,
    overwrite: bool,
    source_info: Optional[dict] = None,
    job_id: Optional[int] = None,
    stop_checker: "StopChecker" = None,
    *,
    force_x264: bool = False,
) -> Tuple[bool, str, str]:
    if not os.path.exists(in_path):
        return False, "", "File not found"

    base, ext = os.path.splitext(in_path)
    ext_lower = ext.lower()

    try:
        ffmpeg_exe = _facade()._resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError:
        return False, "", "ffmpeg not found"
    try:
        source_info = source_info or _facade()._probe_video_info(in_path)
    except Exception as exc:
        return False, "", f"ffprobe failed: {exc}"

    tmp_path = base + ".faststart.tmp.mp4"
    out_path = in_path if (overwrite and ext_lower == ".mp4") else (base + ".faststart.mp4")

    if out_path != in_path and os.path.exists(out_path):
        output_ok, output_error = _facade()._validate_generated_video(out_path, source_info)
        if not output_ok:
            _remove_file_quietly(out_path)
        else:
            return True, out_path, "Already optimized"

    if ext_lower == ".mp4":
        # Compatible container: relocate the moov atom with a stream copy.
        cmd = build_faststart_remux_cmd(ffmpeg_exe, in_path, tmp_path, source_is_mp4=True)
        result = _spawn(cmd, job_id, text=True)
        if result.returncode != 0:
            # A cancel terminates the child (non-zero return); do not treat as a fail.
            if _stopped(stop_checker):
                _remove_file_quietly(tmp_path)
                return False, "", STOPPED_BY_USER
            stderr = _decode_stderr(result.stderr).strip()
            _remove_file_quietly(tmp_path)
            return False, "", f"ffmpeg failed: {stderr[:500]}"
    else:
        # Non-mp4: transcode into an mp4 container, encoder chosen by caps (D8).
        ok, err = _run_nonmp4_faststart_transcode(
            ffmpeg_exe, in_path, tmp_path, job_id, stop_checker, force_x264=force_x264
        )
        if not ok:
            _remove_file_quietly(tmp_path)
            if err == STOPPED_BY_USER:
                return False, "", STOPPED_BY_USER
            if is_requeue_signal(err):
                # Propagate verbatim so faststart_handler can raise JobRequeue (F1).
                return False, "", err
            return False, "", f"ffmpeg failed: {err[:500]}"

    output_ok, output_error = _facade()._validate_generated_video(tmp_path, source_info)
    if not output_ok:
        _remove_file_quietly(tmp_path)
        return False, "", f"Output validation failed: {output_error}"

    try:
        if overwrite and ext_lower == ".mp4":
            _facade().recycle_path(in_path)
            os.replace(tmp_path, in_path)
            try:
                leftover = base + ".faststart.mp4"
                if os.path.exists(leftover):
                    os.remove(leftover)
            except OSError:
                pass
        else:
            os.replace(tmp_path, out_path)
    except OSError as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False, "", f"Replace failed: {e}"

    return True, out_path, "Completed"
