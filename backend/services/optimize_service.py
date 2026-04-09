"""
Video optimisation: transcode, faststart remux, batch pool management.
"""

import logging
import os
import shutil
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from sqlmodel import Session, col, select

from backend.database import engine
from backend.models import AppConfig, Movie
from backend.services.status_manager import StatusManager
from backend.utils.file_utils import can_use_ram_for_faststart, recycle_path
from backend.utils.mp4_atoms import is_probably_faststart_mp4, mp4_top_level_atom_summary
from backend.utils.paths import default_ssd_tmp_dir
from backend.utils.video import _resolve_binary

logger = logging.getLogger("moviegentleman.optimize")

DEFAULT_OPTIMIZE_WORKERS = 3
DEFAULT_SSD_TMP_DIR = default_ssd_tmp_dir()

OPTIMIZE_POOL = ThreadPoolExecutor(max_workers=DEFAULT_OPTIMIZE_WORKERS)
OPTIMIZE_POOL_WORKERS = DEFAULT_OPTIMIZE_WORKERS
OPTIMIZE_POOL_LOCK = threading.Lock()
OPTIMIZE_BATCH_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# App config helpers
# ---------------------------------------------------------------------------

def _get_app_config(session: Session) -> AppConfig:
    config = session.get(AppConfig, 1)
    if config:
        return config
    config = AppConfig(id=1)
    session.add(config)
    session.commit()
    return config


def _get_optimize_pool(session: Session) -> ThreadPoolExecutor:
    global OPTIMIZE_POOL, OPTIMIZE_POOL_WORKERS
    config = _get_app_config(session)
    workers = int(config.optimize_max_workers or DEFAULT_OPTIMIZE_WORKERS)
    workers = max(1, min(8, workers))
    with OPTIMIZE_POOL_LOCK:
        if workers != OPTIMIZE_POOL_WORKERS:
            try:
                OPTIMIZE_POOL.shutdown(wait=False)
            except Exception:
                pass
            OPTIMIZE_POOL = ThreadPoolExecutor(max_workers=workers)
            OPTIMIZE_POOL_WORKERS = workers
    return OPTIMIZE_POOL


# ---------------------------------------------------------------------------
# Faststart remux
# ---------------------------------------------------------------------------

def _run_faststart_remux(in_path: str, overwrite: bool) -> Tuple[bool, str, str]:
    if not os.path.exists(in_path):
        return False, "", "File not found"

    base, ext = os.path.splitext(in_path)
    ext_lower = ext.lower()

    try:
        ffmpeg_exe = _resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError:
        return False, "", "ffmpeg not found"

    tmp_path = base + ".faststart.tmp.mp4"
    out_path = in_path if (overwrite and ext_lower == ".mp4") else (base + ".faststart.mp4")

    if out_path != in_path and os.path.exists(out_path):
        return True, out_path, "Already optimized"

    if ext_lower == ".mp4":
        cmd = [
            ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y",
            "-i", in_path, "-c", "copy", "-movflags", "+faststart", tmp_path,
        ]
    else:
        cmd = [
            ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y",
            "-fflags", "+genpts", "-i", in_path, "-map", "0",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp_path,
        ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        stderr = (result.stderr or "").strip()
        if ext_lower != ".mp4" and "unknown encoder 'libx264'" in stderr.lower():
            cmd2 = [
                ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y",
                "-fflags", "+genpts", "-i", in_path, "-map", "0",
                "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", tmp_path,
            ]
            result2 = subprocess.run(cmd2, capture_output=True, text=True)
            if result2.returncode == 0:
                result = result2
                stderr = ""
            else:
                stderr = (result2.stderr or stderr).strip()

        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        return False, "", f"ffmpeg failed: {stderr[:500]}"

    try:
        if overwrite and ext_lower == ".mp4":
            recycle_path(in_path)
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


def _run_faststart_remux_from_memory(data: bytes, out_path: str) -> Tuple[bool, str, str]:
    try:
        ffmpeg_exe = _resolve_binary("FFMPEG_BIN", "ffmpeg")
    except FileNotFoundError:
        return False, "", "ffmpeg not found"

    cmd = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-y",
        "-i", "pipe:0", "-c", "copy", "-movflags", "+faststart", out_path,
    ]
    result = subprocess.run(cmd, input=data, capture_output=True)
    if result.returncode != 0:
        stderr = (result.stderr or b"").decode(errors="ignore").strip()
        return False, "", f"ffmpeg failed: {stderr[:500]}"
    return True, out_path, "Completed"


# ---------------------------------------------------------------------------
# Probe / transcode helpers
# ---------------------------------------------------------------------------

def _probe_video_info(path: str) -> dict:
    import json

    ffprobe_bin = _resolve_binary("FFPROBE_BIN", "ffprobe")
    cmd = [
        ffprobe_bin, "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,profile,pix_fmt,width,height,bit_rate,avg_frame_rate",
        "-show_entries", "format=duration,bit_rate,format_name", "-of", "json", path,
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or b"").decode(errors="ignore")[:300])

    payload = json.loads(result.stdout.decode("utf-8") or "{}")
    stream = (payload.get("streams") or [{}])[0]
    fmt = payload.get("format") or {}
    return {
        "codec": (stream.get("codec_name") or "").lower(),
        "profile": (stream.get("profile") or "").lower(),
        "pix_fmt": (stream.get("pix_fmt") or "").lower(),
        "width": stream.get("width"),
        "height": stream.get("height"),
        "avg_fps": stream.get("avg_frame_rate"),
        "duration": fmt.get("duration"),
        "bitrate": int(stream.get("bit_rate") or fmt.get("bit_rate") or 0),
        "format": fmt.get("format_name") or "",
    }


def _needs_transcode(info: dict) -> Tuple[bool, List[str]]:
    reasons: List[str] = []
    width = info.get("width") or 0
    height = info.get("height") or 0
    bitrate = info.get("bitrate") or 0
    codec = info.get("codec") or ""
    profile = info.get("profile") or ""
    pix_fmt = info.get("pix_fmt") or ""

    if width > 1920 or height > 1080:
        reasons.append("resolution>1080p")
    if bitrate and bitrate > 12_000_000:
        reasons.append("bitrate_high")
    if codec in {"hevc", "h265"}:
        reasons.append("codec_hevc")
    if "10" in pix_fmt or "10" in profile:
        reasons.append("10bit")

    return (len(reasons) > 0), reasons


def _transcode_optimized(in_path: str, out_path: str) -> Tuple[bool, str]:
    ffmpeg_bin = _resolve_binary("FFMPEG_BIN", "ffmpeg")
    logger.info("event=optimize.transcode_try stage=nvenc_cuda out=%s", os.path.basename(out_path))
    cmd_nvenc_cuda = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-hwaccel", "cuda", "-hwaccel_output_format", "cuda",
        "-i", in_path, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23",
        "-vf", "scale_cuda=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:format=nv12",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out_path,
    ]
    result = subprocess.run(cmd_nvenc_cuda, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode == 0 and os.path.exists(out_path):
        return True, ""

    stderr = (result.stderr or b"").decode(errors="ignore")
    cmd_nvenc_cpu = [
        ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
        "-i", in_path, "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23",
        "-vf", "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", out_path,
    ]
    result_nvenc_cpu = subprocess.run(cmd_nvenc_cpu, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result_nvenc_cpu.returncode == 0 and os.path.exists(out_path):
        return True, ""

    stderr = (result_nvenc_cpu.stderr or result.stderr or b"").decode(errors="ignore")
    if "unknown encoder 'h264_nvenc'" in stderr.lower() or "no nvenc" in stderr.lower():
        cmd_x264 = [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-y",
            "-i", in_path, "-c:v", "libx264", "-preset", "medium", "-crf", "22",
            "-vf", "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", out_path,
        ]
        result2 = subprocess.run(cmd_x264, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result2.returncode == 0 and os.path.exists(out_path):
            return True, ""
        stderr = (result2.stderr or result.stderr or b"").decode(errors="ignore")

    return False, stderr[:500]


# ---------------------------------------------------------------------------
# Mark movie as optimized
# ---------------------------------------------------------------------------

def _mark_movie_optimized(session: Session, movie: Movie) -> None:
    movie.optimized_at = datetime.utcnow()
    session.add(movie)
    session.commit()


# ---------------------------------------------------------------------------
# Single-movie optimize core
# ---------------------------------------------------------------------------

def _optimize_movie_once(
    session: Session,
    movie: Optional[Movie],
    status: Optional[dict] = None,
    label: Optional[str] = None,
    status_callback: Optional[Callable[[str, Optional[str]], None]] = None,
) -> dict:
    def update_status(details: str, action: Optional[str]) -> None:
        text = f"{label}: {details}" if label else details
        if status is not None:
            status.update({"details": text, "action": action})
        if status_callback is not None:
            status_callback(text, action)

    result = {
        "ok": False, "changed": False, "details": "Starting...",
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

    path = movie.path
    base, ext = os.path.splitext(path)
    ext_lower = ext.lower()
    config = _get_app_config(session)
    use_ssd_tmp = bool(config.use_ssd_tmp)
    tmp_dir = (config.ssd_tmp_dir or DEFAULT_SSD_TMP_DIR).strip() or DEFAULT_SSD_TMP_DIR

    info = _probe_video_info(path)
    needs_tc, reasons = _needs_transcode(info)

    if needs_tc:
        result["action"] = "transcode"
        result["details"] = "Transcoding (optimize)..."
        update_status(result["details"], result["action"])
        if not use_ssd_tmp:
            out_path = base + ".optimized.mp4"
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            ok, err = _transcode_optimized(path, out_path)
            if not ok:
                result["details"] = f"Transcode failed: {err}"
                update_status(result["details"], result["action"])
                return result

            old_size = os.path.getsize(path)
            new_size = os.path.getsize(out_path)
            size_ok = new_size < old_size

            if size_ok:
                if ext_lower == ".mp4":
                    try:
                        recycle_path(path)
                        os.replace(out_path, path)
                        result.update({"ok": True, "changed": True, "details": "Optimized and replaced original", "overwritten": True})
                        update_status(result["details"], result["action"])
                        _mark_movie_optimized(session, movie)
                        return result
                    except OSError as e:
                        result["details"] = f"Replace failed: {e}"
                        update_status(result["details"], result["action"])
                        return result
                result.update({"ok": True, "changed": True, "details": "Optimized file created (non-MP4 not overwritten)", "output_path": out_path})
                update_status(result["details"], result["action"])
                _mark_movie_optimized(session, movie)
                return result

            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
            except OSError:
                pass
            result["details"] = "Optimization skipped: size not reduced"
            update_status(result["details"], result["action"])
            _mark_movie_optimized(session, movie)
            return result

        # SSD tmp transcode path
        final_out_path = base + ".optimized.mp4"
        tmp_token = f"{movie.id or 'movie'}_{uuid.uuid4().hex[:8]}"
        tmp_in_path = os.path.join(tmp_dir, f"{tmp_token}{ext_lower}")
        tmp_out_path = os.path.join(tmp_dir, f"{tmp_token}.optimized.mp4")
        tmp_in_copied = False
        tmp_out_moved = False
        try:
            os.makedirs(tmp_dir, exist_ok=True)
            shutil.copy2(path, tmp_in_path)
            tmp_in_copied = True
        except OSError as e:
            result["details"] = f"Temp copy failed: {e}"
            update_status(result["details"], result["action"])
            return result

        try:
            ok, err = _transcode_optimized(tmp_in_path, tmp_out_path)
            if not ok:
                result["details"] = f"Transcode failed: {err}"
                update_status(result["details"], result["action"])
                return result

            old_size = os.path.getsize(path)
            new_size = os.path.getsize(tmp_out_path)
            size_ok = new_size < old_size

            if size_ok:
                if ext_lower == ".mp4":
                    try:
                        recycle_path(path)
                        if os.path.exists(path):
                            os.remove(path)
                        shutil.move(tmp_out_path, path)
                        tmp_out_moved = True
                        result.update({"ok": True, "changed": True, "details": "Optimized and replaced original", "overwritten": True})
                        update_status(result["details"], result["action"])
                        _mark_movie_optimized(session, movie)
                        return result
                    except OSError as e:
                        result["details"] = f"Replace failed: {e}"
                        update_status(result["details"], result["action"])
                        return result
                try:
                    if os.path.exists(final_out_path):
                        os.remove(final_out_path)
                    shutil.move(tmp_out_path, final_out_path)
                    tmp_out_moved = True
                except OSError as e:
                    result["details"] = f"Output move failed: {e}"
                    update_status(result["details"], result["action"])
                    return result
                result.update({"ok": True, "changed": True, "details": "Optimized file created (non-MP4 not overwritten)", "output_path": final_out_path})
                update_status(result["details"], result["action"])
                _mark_movie_optimized(session, movie)
                return result

            try:
                if os.path.exists(tmp_out_path):
                    os.remove(tmp_out_path)
            except OSError:
                pass
            result["details"] = "Optimization skipped: size not reduced"
            update_status(result["details"], result["action"])
            _mark_movie_optimized(session, movie)
            return result
        finally:
            if tmp_in_copied:
                try:
                    if os.path.exists(tmp_in_path):
                        os.remove(tmp_in_path)
                except OSError:
                    pass
            if not tmp_out_moved:
                try:
                    if os.path.exists(tmp_out_path):
                        os.remove(tmp_out_path)
                except OSError:
                    pass

    if ext_lower == ".mp4":
        result["action"] = "faststart"
        result["details"] = "Optimizing faststart..."
        update_status(result["details"], result["action"])
        if not use_ssd_tmp:
            ok, out_path, details = _run_faststart_remux(path, overwrite=True)
            result.update({"ok": bool(ok), "changed": bool(ok and details != "Already optimized"), "details": details or "Already optimized"})
            if ok and out_path == path:
                result["overwritten"] = True
            update_status(result["details"], result["action"])
            if ok:
                _mark_movie_optimized(session, movie)
            return result

        tmp_token = f"{movie.id or 'movie'}_{uuid.uuid4().hex[:8]}"
        tmp_in_path = os.path.join(tmp_dir, f"{tmp_token}{ext_lower}")
        tmp_out_path = os.path.join(tmp_dir, f"{tmp_token}.faststart.tmp.mp4")
        tmp_in_copied = False
        tmp_out_moved = False
        try:
            os.makedirs(tmp_dir, exist_ok=True)
            size = os.path.getsize(path)
            if can_use_ram_for_faststart(size):
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError as e:
                    result["details"] = f"Memory load failed: {e}"
                    update_status(result["details"], result["action"])
                    return result
                ok, out_path, details = _run_faststart_remux_from_memory(data, tmp_out_path)
            else:
                shutil.copy2(path, tmp_in_path)
                tmp_in_copied = True
                ok, out_path, details = _run_faststart_remux(tmp_in_path, overwrite=True)

            result.update({"ok": bool(ok), "changed": bool(ok and details != "Already optimized"), "details": details or "Already optimized"})
            if ok:
                if out_path == tmp_in_path:
                    try:
                        if os.path.exists(path):
                            os.remove(path)
                        shutil.move(tmp_in_path, path)
                        tmp_out_moved = True
                        result["overwritten"] = True
                    except OSError as e:
                        result["details"] = f"Replace failed: {e}"
                        update_status(result["details"], result["action"])
                        return result
                elif out_path == tmp_out_path:
                    try:
                        if os.path.exists(path):
                            os.remove(path)
                        shutil.move(tmp_out_path, path)
                        tmp_out_moved = True
                        result["overwritten"] = True
                    except OSError as e:
                        result["details"] = f"Replace failed: {e}"
                        update_status(result["details"], result["action"])
                        return result
            update_status(result["details"], result["action"])
            if ok:
                _mark_movie_optimized(session, movie)
            return result
        finally:
            if tmp_in_copied:
                try:
                    if os.path.exists(tmp_in_path):
                        os.remove(tmp_in_path)
                except OSError:
                    pass
            if not tmp_out_moved:
                try:
                    if os.path.exists(tmp_out_path):
                        os.remove(tmp_out_path)
                except OSError:
                    pass

    result.update({"ok": True, "details": "No optimization needed"})
    update_status(result["details"], result["action"])
    _mark_movie_optimized(session, movie)
    return result


# ---------------------------------------------------------------------------
# Single-movie optimize (background task wrapper)
# ---------------------------------------------------------------------------

def _optimize_movie_once_by_id(
    movie_id: int, label: Optional[str] = None,
    status_callback: Optional[Callable[[str, Optional[str]], None]] = None,
    stop_checker: Optional[Callable[[], bool]] = None,
) -> dict:
    if stop_checker is not None and stop_checker():
        return {"ok": False, "changed": False, "details": "Stopped by user", "action": None}
    with Session(engine) as session:
        movie = session.get(Movie, movie_id)
        return _optimize_movie_once(session, movie, None, label, status_callback)


def _enqueue_optimize_movie(movie_id: int) -> None:
    with Session(engine) as session:
        pool = _get_optimize_pool(session)
    pool.submit(_optimize_movie_task, movie_id)


def _optimize_movie_task(movie_id: int) -> None:
    sm = StatusManager.get()
    sm.optimize_items[movie_id] = {
        "is_running": True, "ok": False, "details": "Starting...",
        "action": None, "output_path": "", "overwritten": False,
    }

    try:
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            result = _optimize_movie_once(session, movie, sm.optimize_items[movie_id])
            sm.optimize_items[movie_id].update({
                "ok": bool(result.get("ok")),
                "details": result.get("details", "Unknown"),
                "action": result.get("action"),
                "output_path": result.get("output_path", ""),
                "overwritten": bool(result.get("overwritten", False)),
            })
    except Exception as e:
        sm.optimize_items[movie_id].update({"details": f"Error: {e}"})
    finally:
        sm.optimize_items[movie_id]["is_running"] = False


# ---------------------------------------------------------------------------
# Batch optimize
# ---------------------------------------------------------------------------

def optimize_batch_task(movie_ids: Optional[List[int]] = None) -> None:
    sm = StatusManager.get()
    status = sm.optimize_batch
    if status.is_running:
        return

    status.start(processed=0, skipped=0, failed=0, action=None, tasks={}, last_error="")

    try:
        with Session(engine) as session:
            pool = _get_optimize_pool(session)
            if movie_ids:
                movies = session.exec(select(Movie).where(col(Movie.id).in_(movie_ids))).all()
            else:
                movies = session.exec(select(Movie)).all()

            status.total = len(movies)
            if not movies:
                status.details = "No movies to process"
                status.is_running = False
                return

            futures = {}
            completed = 0

            def stop_requested() -> bool:
                return bool(status.stop_requested)

            def batch_status_callback(details: str, action: Optional[str]) -> None:
                with OPTIMIZE_BATCH_LOCK:
                    if status.stop_requested:
                        return
                    status.details = details
                    status.action = action
                    label = details.split(":", 1)[0].strip() if ":" in details else "task"
                    if not hasattr(status, 'tasks') or not isinstance(status.tasks, dict):
                        status.tasks = {}
                    status.tasks[label] = details

            for movie in movies:
                if status.stop_requested:
                    status.details = "Stopping..."
                    break
                basename = os.path.basename(movie.path or "")
                label = basename or "unknown"
                if movie.optimized_at:
                    completed += 1
                    with OPTIMIZE_BATCH_LOCK:
                        status.current = completed
                        status.details = f"{label}: Skipped (already optimized)"
                        status.skipped += 1
                    continue
                future = pool.submit(_optimize_movie_once_by_id, movie.id, label, batch_status_callback, stop_requested)
                futures[future] = label

            for future in as_completed(futures):
                if status.stop_requested:
                    for pending in futures:
                        if not pending.done():
                            pending.cancel()
                    break
                label = futures[future]
                try:
                    result = future.result()
                except Exception as e:
                    completed += 1
                    with OPTIMIZE_BATCH_LOCK:
                        status.current = completed
                        status.failed += 1
                        status.last_error = str(e)
                        status.details = f"{label}: Error: {e}"
                        if hasattr(status, 'tasks') and isinstance(status.tasks, dict):
                            status.tasks.pop(label, None)
                    continue

                ok = bool(result.get("ok"))
                changed = bool(result.get("changed"))
                details = result.get("details", "")
                completed += 1
                with OPTIMIZE_BATCH_LOCK:
                    status.current = completed
                    status.details = f"{label}: {details}" if details else f"{label}: Done"
                    if hasattr(status, 'tasks') and isinstance(status.tasks, dict):
                        status.tasks.pop(label, None)
                    if details == "Stopped by user":
                        status.skipped += 1
                    elif ok and changed:
                        status.processed += 1
                    elif ok:
                        status.skipped += 1
                    else:
                        status.failed += 1
                        status.last_error = details
    except Exception as e:
        status.last_error = str(e)
        status.details = f"Error: {e}"
    finally:
        status.is_running = False
        if status.stop_requested:
            status.details = "Stopped by user"
        elif not status.details.startswith("Error:"):
            status.details = (
                f"Completed (processed {status.processed}, "
                f"skipped {status.skipped}, "
                f"failed {status.failed})"
            )


# ---------------------------------------------------------------------------
# Faststart tasks (single, batch, merge)
# ---------------------------------------------------------------------------

def faststart_remux_task(movie_id: int, overwrite: bool = True) -> None:
    sm = StatusManager.get()
    sm.faststart_items[movie_id] = {
        "is_running": True, "ok": False, "details": "Starting...",
        "output_path": "", "overwrite": overwrite,
    }

    try:
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            if not movie or not movie.path:
                sm.faststart_items[movie_id].update({"details": "Movie not found", "is_running": False})
                return
            in_path = movie.path
            if not os.path.exists(in_path):
                sm.faststart_items[movie_id].update({"details": "File not found", "is_running": False})
                return

            base, ext = os.path.splitext(in_path)
            ext_lower = ext.lower()
            effective_overwrite = overwrite and ext_lower == ".mp4"
            sm.faststart_items[movie_id]["overwrite"] = effective_overwrite

            if ext_lower == ".mp4":
                summary = mp4_top_level_atom_summary(in_path, max_scan_bytes=64 * 1024 * 1024)
                is_fragmented = bool(summary.get("is_fragmented"))
                if is_probably_faststart_mp4(in_path) and not is_fragmented:
                    sm.faststart_items[movie_id].update({"ok": True, "details": "Already optimized", "output_path": in_path, "is_running": False})
                    return
            else:
                out_path = base + ".faststart.mp4"
                if os.path.exists(out_path):
                    sm.faststart_items[movie_id].update({"ok": True, "details": "Already optimized", "output_path": out_path, "is_running": False})
                    return

            sm.faststart_items[movie_id]["details"] = "Optimizing..." if ext_lower == ".mp4" else "Transcoding to MP4..."
            ok, out_path, details = _run_faststart_remux(in_path, overwrite=effective_overwrite)
            sm.faststart_items[movie_id].update({"ok": ok, "details": details, "output_path": out_path if ok else "", "is_running": False})
    except Exception as e:
        sm.faststart_items[movie_id].update({"details": f"Error: {e}", "is_running": False})


def faststart_batch_task(movie_ids: Optional[List[int]] = None, overwrite: bool = True) -> None:
    sm = StatusManager.get()
    status = sm.faststart_batch
    if status.is_running:
        return

    status.start(processed=0, skipped=0, last_error="")

    try:
        with Session(engine) as session:
            if movie_ids:
                movies = session.exec(select(Movie).where(col(Movie.id).in_(movie_ids))).all()
            else:
                movies = session.exec(select(Movie)).all()

            status.total = len(movies)
            if not movies:
                status.details = "No movies to process"
                status.is_running = False
                return

            for idx, movie in enumerate(movies):
                status.current = idx + 1
                path = getattr(movie, "path", "") or ""
                status.details = f"Checking: {os.path.basename(path) or 'unknown'}"

                base, ext = os.path.splitext(path)
                ext_lower = ext.lower()
                if not os.path.exists(path):
                    status.skipped += 1
                    continue

                if ext_lower == ".mp4":
                    summary = mp4_top_level_atom_summary(path, max_scan_bytes=64 * 1024 * 1024)
                    is_fragmented = bool(summary.get("is_fragmented"))
                    if is_probably_faststart_mp4(path) and not is_fragmented:
                        status.skipped += 1
                        continue
                else:
                    out_path = base + ".faststart.mp4"
                    if os.path.exists(out_path):
                        status.skipped += 1
                        continue

                status.details = (
                    f"Optimizing: {os.path.basename(path)}"
                    if ext_lower == ".mp4"
                    else f"Transcoding: {os.path.basename(path)}"
                )
                ok, _, details = _run_faststart_remux(path, overwrite=(overwrite and ext_lower == ".mp4"))
                if ok:
                    status.processed += 1
                else:
                    status.last_error = details
    except Exception as e:
        status.last_error = str(e)
        status.details = f"Error: {e}"
    finally:
        status.is_running = False
        if not status.details.startswith("Error:"):
            status.details = f"Completed (processed {status.processed}, skipped {status.skipped})"


def faststart_merge_task() -> None:
    sm = StatusManager.get()
    status = sm.faststart_merge
    if status.is_running:
        return

    status.start(processed=0, skipped=0, failed=0, last_error="")

    try:
        with Session(engine) as session:
            movies = session.exec(select(Movie)).all()
            status.total = len(movies)
            if not movies:
                status.details = "No movies to process"
                status.is_running = False
                return

            for idx, movie in enumerate(movies):
                status.current = idx + 1
                path = getattr(movie, "path", "") or ""
                status.details = f"Checking: {os.path.basename(path) or 'unknown'}"
                if not path or not os.path.exists(path):
                    status.skipped += 1
                    continue

                base, ext = os.path.splitext(path)
                ext_lower = ext.lower()
                fast_path = base + ".faststart.mp4"
                if not os.path.exists(fast_path):
                    status.skipped += 1
                    continue

                status.details = f"Replacing: {os.path.basename(path)}"
                try:
                    recycle_path(path)
                    if ext_lower == ".mp4":
                        os.replace(fast_path, path)
                        status.processed += 1
                    else:
                        new_path = base + ".mp4"
                        os.replace(fast_path, new_path)
                        movie.path = new_path
                        movie.filename = os.path.basename(new_path)
                        session.add(movie)
                        session.commit()
                        status.processed += 1
                except OSError as e:
                    status.failed += 1
                    status.last_error = str(e)
    except Exception as e:
        status.last_error = str(e)
        status.details = f"Error: {e}"
    finally:
        status.is_running = False
        if not status.details.startswith("Error:"):
            status.details = (
                f"Completed (processed {status.processed}, "
                f"skipped {status.skipped}, "
                f"failed {status.failed})"
            )
