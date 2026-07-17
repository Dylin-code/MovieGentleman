"""
Single-movie optimisation state machine (D7 policy — T2.3) and the playability
write-back (F4).

Cross-cutting seams (``probe_media``, ``_transcode_optimized``,
``_run_faststart_remux``, ``recycle_path``) are resolved through the façade
module at call time so monkeypatches on
``backend.services.optimize_service`` keep working — see
:mod:`backend.services.optimize.common`.
"""

import logging
import os
import shutil
import uuid
from datetime import datetime, timezone
from typing import Callable, Optional, Tuple

from sqlmodel import Session

from backend.media.policy import decide_action, is_browser_compatible, needs_downscale
from backend.models import AppConfig, Movie
from backend.services.app_config import get_app_config
from backend.utils.fs import remove_file_quietly as _remove_file_quietly
from backend.services.optimize.common import (
    DEFAULT_SSD_TMP_DIR,
    STOPPED_BY_USER,
    StopChecker,
    _facade,
    _stopped,
    is_requeue_signal,
    requeue_reason,
)

logger = logging.getLogger("moviegentleman.optimize")


# ---------------------------------------------------------------------------
# Mark movie as optimized / playability write-back
# ---------------------------------------------------------------------------

def _mark_movie_optimized(session: Session, movie: Movie) -> None:
    """Stamp ``optimized_at`` so a completed attempt is not re-enqueued."""
    movie.optimized_at = datetime.now(timezone.utc)
    session.add(movie)
    session.commit()


def _set_movie_playability(
    session: Session,
    movie: Movie,
    *,
    web_ready: bool,
    processing_state: str,
    error: Optional[str] = None,
) -> None:
    """Persist the pipeline outcome (``web_ready`` + state) on the movie row.

    ``web_ready`` and ``processing_state`` are set **independently** (F4): a
    ``failed`` optimisation of an already-compatible file keeps ``web_ready=True``
    while recording the failure, and ``ready`` is only ever reached on success.
    ``last_error`` is cleared on ``ready`` and set from ``error`` otherwise.
    """
    movie.web_ready = web_ready
    movie.processing_state = processing_state
    if processing_state == "ready":
        movie.last_error = None
    elif error is not None:
        movie.last_error = error
    session.add(movie)
    session.commit()


def _mark_playable_ready(session: Session, movie: Movie, *, web_ready: bool = True) -> None:
    """Shortcut for the success path: mark the movie ``ready`` and web-ready."""
    _set_movie_playability(session, movie, web_ready=web_ready, processing_state="ready")


def _reprobe_web_ready(path: str) -> bool:
    """Return whether ``path`` is now browser-playable.

    web-readiness is *browser compatibility* (F4), not faststart: a compatible
    file that merely lacks faststart is still playable. A failed re-probe means
    "not confirmed playable".
    """
    try:
        return is_browser_compatible(_facade().probe_media(path))[0]
    except Exception:  # noqa: BLE001 — a failed re-probe means "not confirmed ready"
        return False


# ---------------------------------------------------------------------------
# Staging transcode (SSD-tmp aware)
# ---------------------------------------------------------------------------

def _transcode_to_staging(
    in_path: str,
    source_info: dict,
    config: AppConfig,
    job_id: Optional[int],
    stop_checker: "StopChecker" = None,
    *,
    force_x264: bool = False,
) -> Tuple[bool, str, str]:
    """Transcode ``in_path`` into an mp4 staging file beside the source.

    Honours the SSD-tmp option (copy to fast scratch, transcode there, move the
    result back) but always lands the finished file at
    ``<base>.optimizing.tmp.mp4`` next to the original, ready to be placed.
    ``stop_checker`` is forwarded to the encode ladder so a cancel aborts it (F3);
    ``force_x264`` pins the ladder to CPU x264 on a requeued run (F1). Returns
    ``(ok, err, staging_path)`` — ``err`` may be a requeue signal.
    """
    base, ext = os.path.splitext(in_path)
    staging = base + ".optimizing.tmp.mp4"
    ext_lower = ext.lower()

    if not bool(config.use_ssd_tmp):
        _remove_file_quietly(staging)
        ok, err = _facade()._transcode_optimized(
            in_path, staging, source_info, job_id, stop_checker, force_x264=force_x264
        )
        return ok, err, staging

    tmp_dir = (config.ssd_tmp_dir or DEFAULT_SSD_TMP_DIR).strip() or DEFAULT_SSD_TMP_DIR
    token = uuid.uuid4().hex[:8]
    tmp_in = os.path.join(tmp_dir, f"{token}{ext_lower}")
    tmp_out = os.path.join(tmp_dir, f"{token}.optimized.mp4")
    try:
        os.makedirs(tmp_dir, exist_ok=True)
        shutil.copy2(in_path, tmp_in)
    except OSError as exc:
        return False, f"Temp copy failed: {exc}", staging
    try:
        ok, err = _facade()._transcode_optimized(
            tmp_in, tmp_out, source_info, job_id, stop_checker, force_x264=force_x264
        )
        if not ok:
            return False, err, staging
        _remove_file_quietly(staging)
        shutil.move(tmp_out, staging)
        return True, "", staging
    finally:
        _remove_file_quietly(tmp_in)
        _remove_file_quietly(tmp_out)


# ---------------------------------------------------------------------------
# Single-movie optimize core (D7 policy — T2.3)
# ---------------------------------------------------------------------------

def _optimize_movie_once(
    session: Session,
    movie: Optional[Movie],
    status: Optional[dict] = None,
    label: Optional[str] = None,
    status_callback: Optional[Callable[[str, Optional[str]], None]] = None,
    job_id: Optional[int] = None,
    stop_checker: "StopChecker" = None,
    *,
    force_x264: bool = False,
) -> dict:
    """Optimise one movie using the D7 policy.

    The action comes from :func:`backend.media.policy.decide_action` +
    :func:`needs_downscale`, replacing the old quality heuristic:

    * ``transcode`` (browser-incompatible) — transcode; **kept even if larger**
      because playability beats file size. A non-mp4 source becomes
      ``<base>.mp4`` and the movie is repointed at it (original recycled).
    * compatible but oversized — transcode with the legacy "skip if not smaller"
      rule (the original is already playable, so it stays web-ready).
    * ``remux`` — faststart remux in place.
    * ``none`` — nothing to do; already web-ready.

    ``web_ready`` reflects *browser compatibility* only (F4): faststart / size
    are optimisation goals, not playability gates. So an optimisation that fails
    on an already-compatible file leaves ``web_ready=True`` (the file still
    plays) while recording ``processing_state='failed'`` + ``last_error``;
    ``ready`` is reached only on success. ``stop_checker`` lets a cancel abort
    the encode ladder mid-run (F3): the run returns ``stopped=True`` and does
    **not** touch playability (the cancel path owns the terminal state).
    """
    def update_status(details: str, action: Optional[str]) -> None:
        text = f"{label}: {details}" if label else details
        if status is not None:
            status.update({"details": text, "action": action})
        if status_callback is not None:
            status_callback(text, action)

    result = {
        "ok": False, "changed": False, "details": "Starting...", "stopped": False,
        "action": None, "output_path": "", "overwritten": False,
    }
    update_status(result["details"], result["action"])
    if not movie or not movie.path:
        result["details"] = "Movie not found"
        update_status(result["details"], result["action"])
        return result
    if not os.path.exists(movie.path):
        result["details"] = "Video file not found"
        update_status(result["details"], result["action"])
        return result

    if _stopped(stop_checker):
        # Cancelled before any work — leave playability to the cancel path.
        result.update({"stopped": True, "details": STOPPED_BY_USER})
        update_status(result["details"], result["action"])
        return result

    movie.processing_state = "processing"
    session.add(movie)
    session.commit()

    path = movie.path
    config = get_app_config(session)

    try:
        info = _facade().probe_media(path)
    except Exception as exc:  # noqa: BLE001 — a probe failure fails the optimize
        result["details"] = f"Probe failed: {exc}"
        update_status(result["details"], result["action"])
        # Can't reassess compatibility — preserve the existing web_ready rather
        # than downgrading a file that may still be playable (F4).
        _set_movie_playability(
            session, movie, web_ready=bool(movie.web_ready), processing_state="failed",
            error=result["details"],
        )
        return result

    action = decide_action(info)
    downscale, _dr = needs_downscale(info)
    compatible, _cr = is_browser_compatible(info)
    # The integrity validator only reads the source duration from source_info.
    source_info = {"duration": info.duration}

    # --- transcode: browser-incompatible OR compatible-but-oversized ---
    if action == "transcode" or downscale:
        # (a) When the reason is incompatibility, playability wins over size —
        # keep the transcode even if larger. The "skip if not smaller" rule is
        # reserved for the compatible-but-downscale case.
        keep_regardless = action == "transcode"
        return _optimize_via_transcode(
            session, movie, source_info, config, keep_regardless, update_status,
            result, job_id, original_compatible=compatible, stop_checker=stop_checker,
            force_x264=force_x264,
        )

    # --- remux: compatible mp4 that only lacks faststart ---
    if action == "remux":
        result["action"] = "faststart"
        result["details"] = "Optimizing faststart..."
        update_status(result["details"], result["action"])
        ok, out_path, details = _facade()._run_faststart_remux(
            path, overwrite=True, source_info=source_info, job_id=job_id, stop_checker=stop_checker,
        )
        if details == STOPPED_BY_USER:
            result.update({"stopped": True, "details": STOPPED_BY_USER})
            update_status(result["details"], result["action"])
            return result
        result.update({
            "changed": bool(ok and details != "Already optimized"),
            "details": details or "Already optimized",
            "overwritten": bool(ok and out_path == path),
        })
        update_status(result["details"], result["action"])
        if not ok:
            # Remux failed but the file was already compatible → still playable.
            _set_movie_playability(
                session, movie, web_ready=compatible, processing_state="failed", error=details,
            )
            return result
        web_ready = _reprobe_web_ready(path)
        result["ok"] = web_ready
        _mark_movie_optimized(session, movie)
        if web_ready:
            _mark_playable_ready(session, movie)
        else:
            result["details"] = "Remux completed but file is still not web-ready"
            _set_movie_playability(
                session, movie, web_ready=False, processing_state="failed",
                error=result["details"],
            )
        return result

    # --- none: already browser-playable ---
    result.update({"ok": True, "details": "No optimization needed"})
    update_status(result["details"], result["action"])
    _mark_movie_optimized(session, movie)
    _mark_playable_ready(session, movie)
    return result


def _optimize_via_transcode(
    session: Session,
    movie: Movie,
    source_info: dict,
    config: AppConfig,
    keep_regardless: bool,
    update_status: Callable[[str, Optional[str]], None],
    result: dict,
    job_id: Optional[int],
    *,
    original_compatible: bool,
    stop_checker: "StopChecker" = None,
    force_x264: bool = False,
) -> dict:
    """Transcode ``movie`` to a web-ready mp4 and place the result (design D7).

    ``original_compatible`` is the source file's browser compatibility measured
    before the transcode; on failure the original file is untouched, so it is
    reused as ``web_ready`` (F4) — a compatible source stays playable even when
    the optimisation fails. A cancel (``stop_checker``) aborts with
    ``stopped=True`` and does not change playability.

    When the caps-driven ladder asks to requeue (a GPU-pool job whose NVENC
    variants failed, F1) the result carries ``requeue=True`` + ``fallback_reason``
    and playability is left untouched — the requeued job (``force_x264``) owns the
    terminal state, so this is neither success nor failure.
    """
    path = movie.path
    base, ext = os.path.splitext(path)
    ext_lower = ext.lower()

    result["action"] = "transcode"
    result["details"] = "Transcoding (optimize)..."
    update_status(result["details"], result["action"])

    ok, err, staging = _transcode_to_staging(
        path, source_info, config, job_id, stop_checker, force_x264=force_x264
    )
    if not ok:
        _remove_file_quietly(staging)
        if err == STOPPED_BY_USER:
            result.update({"stopped": True, "details": STOPPED_BY_USER})
            update_status(result["details"], result["action"])
            return result
        if is_requeue_signal(err):
            # Not a failure: hand back so the handler raises JobRequeue → CPU_HEAVY
            # with force_x264 (F1). Leave the movie 'processing' — the requeued job
            # converges its terminal state — so playability is untouched here.
            result.update({"requeue": True, "fallback_reason": requeue_reason(err)})
            update_status("Requeued for CPU x264", result["action"])
            return result
        result["details"] = f"Transcode failed: {err}"
        update_status(result["details"], result["action"])
        _set_movie_playability(
            session, movie, web_ready=original_compatible, processing_state="failed",
            error=result["details"],
        )
        return result

    try:
        old_size = os.path.getsize(path)
        new_size = os.path.getsize(staging)
    except OSError as exc:
        _remove_file_quietly(staging)
        result["details"] = f"Size check failed: {exc}"
        update_status(result["details"], result["action"])
        _set_movie_playability(
            session, movie, web_ready=original_compatible, processing_state="failed",
            error=result["details"],
        )
        return result

    # Compatible-but-oversized only: a transcode that did not shrink the file is
    # skipped — the original is already browser-playable, so it stays web-ready.
    if (not keep_regardless) and new_size >= old_size:
        _remove_file_quietly(staging)
        result.update({"ok": True, "details": "Optimization skipped: size not reduced"})
        update_status(result["details"], result["action"])
        _mark_movie_optimized(session, movie)
        _mark_playable_ready(session, movie)
        return result

    # (b) Place the transcoded mp4. A non-mp4 source becomes ``<base>.mp4`` and
    # the movie is repointed at it (original recycled) so the stream endpoint
    # serves the playable file; an mp4 source is replaced in place.
    final_path = path if ext_lower == ".mp4" else base + ".mp4"
    try:
        _facade().recycle_path(path)
        if final_path != path:
            _remove_file_quietly(final_path)
        shutil.move(staging, final_path)
    except OSError as exc:
        _remove_file_quietly(staging)
        result["details"] = f"Replace failed: {exc}"
        update_status(result["details"], result["action"])
        _set_movie_playability(
            session, movie, web_ready=original_compatible, processing_state="failed",
            error=result["details"],
        )
        return result

    overwritten = final_path == path
    if not overwritten:
        movie.path = final_path
        movie.filename = os.path.basename(final_path)
        session.add(movie)
        session.commit()

    web_ready = _reprobe_web_ready(final_path)
    result.update({
        "ok": web_ready,
        "changed": True,
        "overwritten": overwritten,
        "output_path": "" if overwritten else final_path,
        "details": "Optimized and replaced original" if overwritten else "Optimized to MP4",
    })
    _mark_movie_optimized(session, movie)
    if web_ready:
        _mark_playable_ready(session, movie)
    else:
        result["details"] = "Transcode completed but file is still not web-ready"
        _set_movie_playability(
            session, movie, web_ready=False, processing_state="failed", error=result["details"],
        )
    return result
