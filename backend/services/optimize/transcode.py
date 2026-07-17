"""
The caps-driven transcode ladder (design D8) with the global x264 slot,
requeue-for-CPU semantics (F1) and cooperative cancel (F3).

Cross-cutting seams (``_resolve_binary``, ``_probe_video_info``,
``_validate_generated_video``, ``_run_transcode_attempt``,
``detect_capabilities``) are resolved through the façade module at call time so
monkeypatches on ``backend.services.optimize_service`` keep working — see
:mod:`backend.services.optimize.common`.
"""

import logging
import os
from typing import List, Optional, Tuple

from backend.media.ffmpeg import TRANSCODE_X264, build_transcode_cmd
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
)

logger = logging.getLogger("moviegentleman.optimize")


def _run_transcode_attempt(
    cmd: List[str], out_path: str, source_info: dict, job_id: Optional[int] = None
) -> Tuple[bool, str]:
    _remove_file_quietly(out_path)
    result = _spawn(cmd, job_id)
    if result.returncode != 0 or not os.path.exists(out_path):
        _remove_file_quietly(out_path)
        return False, _decode_stderr(result.stderr)[:500]

    output_ok, output_error = _facade()._validate_generated_video(out_path, source_info)
    if not output_ok:
        _remove_file_quietly(out_path)
        return False, f"Output validation failed: {output_error}"
    return True, ""


def _transcode_optimized(
    in_path: str,
    out_path: str,
    source_info: Optional[dict] = None,
    job_id: Optional[int] = None,
    stop_checker: "StopChecker" = None,
    *,
    force_x264: bool = False,
) -> Tuple[bool, str]:
    """Transcode ``in_path`` to a web-ready mp4 via the caps-driven ladder (D8).

    The ordered attempts come from :func:`transcode_variants` for this process's
    detected capabilities: NVENC (full-GPU then CPU-decode) when available, then
    x264 as the terminal fallback; a machine without NVENC goes straight to x264.

    Pool routing (F1): the x264 fallback is CPU-bound, so a GPU-pool job (NVENC
    present, and not already a forced-x264 requeue) must **not** run it inline in
    a scarce GPU slot. When such a job exhausts its NVENC variants it returns a
    requeue signal (:func:`is_requeue_signal`) instead of encoding x264 — the
    scheduler then requeues it into the ``CPU_HEAVY`` pool with ``force_x264``.
    ``force_x264`` pins the ladder to ``[x264]`` and runs it inline (the requeued
    run), and a machine without NVENC already runs x264 inline in ``CPU_HEAVY``
    (its enqueue-time pool) — neither can recur.

    The x264 attempt (whatever the source) holds the global
    :data:`X264_FALLBACK_SEMAPHORE` so at most one software encode runs at once,
    and logs an ``event=transcode.fallback`` warning naming the reason
    (``nvenc_unavailable`` vs ``nvenc_failed_requeued``).

    The ladder is checked against ``stop_checker`` **before each attempt** and
    **after each failed attempt** — and, for x264, while waiting for the slot —
    so a cancel aborts immediately (cleaning the partial output) and returns
    :data:`STOPPED_BY_USER` rather than falling back to a heavier encoder or
    requeuing (F3): cancel is checked right before the requeue decision too.
    """
    ffmpeg_bin = _facade()._resolve_binary("FFMPEG_BIN", "ffmpeg")
    source_info = source_info or _facade()._probe_video_info(in_path)
    caps = _facade().detect_capabilities()

    variants = [TRANSCODE_X264] if force_x264 else _facade().transcode_variants(caps)
    requeue_instead_of_x264 = caps.has_nvenc and not force_x264

    stderr = ""
    nvenc_err = ""  # last NVENC failure, surfaced as the x264 fallback reason
    for variant in variants:
        if _stopped(stop_checker):
            _remove_file_quietly(out_path)
            return False, STOPPED_BY_USER

        if variant == TRANSCODE_X264 and requeue_instead_of_x264:
            # NVENC exhausted in the GPU pool — hand back to the scheduler to
            # requeue into CPU_HEAVY (cancel already checked immediately above).
            _remove_file_quietly(out_path)
            logger.warning(
                "event=transcode.requeue reason=nvenc_failed:%s out=%s",
                nvenc_err[:200], os.path.basename(out_path),
            )
            return False, _requeue_signal(nvenc_err or stderr)

        cmd = build_transcode_cmd(ffmpeg_bin, in_path, out_path, variant)

        if variant == TRANSCODE_X264:
            reason = "nvenc_failed_requeued" if force_x264 else "nvenc_unavailable"
            logger.warning(
                "event=transcode.fallback reason=%s out=%s", reason, os.path.basename(out_path)
            )
            if not _acquire_x264_slot(stop_checker):
                _remove_file_quietly(out_path)
                return False, STOPPED_BY_USER
            try:
                ok, err = _facade()._run_transcode_attempt(cmd, out_path, source_info, job_id)
            finally:
                X264_FALLBACK_SEMAPHORE.release()
        else:
            logger.info(
                "event=optimize.transcode_try stage=%s out=%s", variant, os.path.basename(out_path)
            )
            ok, err = _facade()._run_transcode_attempt(cmd, out_path, source_info, job_id)
            nvenc_err = err or nvenc_err

        if ok:
            return True, ""
        stderr = err or stderr
        if _stopped(stop_checker):
            _remove_file_quietly(out_path)
            return False, STOPPED_BY_USER

    return False, stderr[:500]
