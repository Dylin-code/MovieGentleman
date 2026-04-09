"""
Actress recognition pipeline: web scraping, face-embedding matching, CLIP matching.
"""

import logging
import os
from typing import Callable, List, Optional, Tuple

from sqlmodel import Session, select

from backend.database import engine
from backend.models import (
    ActressEmbedding,
    ActressFaceEmbedding,
    Movie,
    MovieEmbedding,
    MovieFaceEmbedding,
)
from backend.services.embedding_utils import (
    bytes_to_float_tensor,
    float_list_to_bytes,
    iter_even_timestamps,
    safe_close_images,
    split_actress_names,
)
from backend.services.status_manager import StatusManager
from backend.utils.video import get_video_duration, sample_video_frames
from backend.clip_poc.clip_infer import get_image_embedding

logger = logging.getLogger("moviegentleman.actress")


# ---------------------------------------------------------------------------
# Face extraction helpers
# ---------------------------------------------------------------------------

def _extract_face_samples_from_video(
    video_path: str,
    target_faces: int = 20,
    max_frames: int = 96,
    initial_frames: int = 12,
    max_faces_per_frame: int = 1,
    require_female: bool = False,
) -> Tuple[List[object], int]:
    try:
        from backend.utils.face_embedding import extract_face_embeddings_from_images  # type: ignore
    except Exception as e:
        raise RuntimeError("Face embedding module not available") from e

    duration = float(get_video_duration(video_path))
    if duration <= 0:
        return [], 0

    target_faces = max(1, int(target_faces))
    max_frames = max(1, int(max_frames))
    desired_total = max(1, int(initial_frames))
    seen_ts: set = set()
    frames_sampled = 0
    all_samples: List[object] = []

    while frames_sampled < max_frames and len(all_samples) < target_faces:
        desired_total = min(max_frames, desired_total)
        candidate_ts = iter_even_timestamps(duration_s=duration, total=desired_total, margin_s=1.0)
        new_ts: List[float] = []
        for t in candidate_ts:
            key = round(float(t), 3)
            if key in seen_ts:
                continue
            seen_ts.add(key)
            new_ts.append(float(t))

        if not new_ts:
            break

        images = sample_video_frames(video_path, timestamps=new_ts, count=len(new_ts), max_side=512)
        frames_sampled += len(new_ts)
        if images:
            try:
                batch_samples = extract_face_embeddings_from_images(
                    images=images,
                    max_faces_per_image=max(1, int(max_faces_per_frame)),
                    require_female=bool(require_female),
                )
                all_samples.extend(batch_samples)
            finally:
                safe_close_images(images)

        if desired_total >= max_frames:
            break
        desired_total = min(max_frames, desired_total * 2)

    return all_samples, int(frames_sampled)


# ---------------------------------------------------------------------------
# Movie face embedding upsert
# ---------------------------------------------------------------------------

def _upsert_movie_face_embedding(
    session: Session,
    movie: Movie,
    target_faces: int = 20,
    max_frames: int = 96,
    force: bool = False,
    require_female: bool = True,
    model_name: str = "insightface-buffalo_l",
) -> bool:
    if not movie.id or not movie.path or not os.path.exists(movie.path):
        return False

    row = session.exec(select(MovieFaceEmbedding).where(MovieFaceEmbedding.movie_id == movie.id)).first()
    if row is not None and (not force) and row.vector and int(row.dim or 0) > 0 and int(row.sample_face_count or 0) > 0:
        return False

    try:
        from backend.utils.face_embedding import compute_centroid_from_samples  # type: ignore
    except Exception:
        return False

    samples, _frames = _extract_face_samples_from_video(
        video_path=movie.path, target_faces=target_faces, max_frames=max_frames,
        initial_frames=min(12, max_frames), max_faces_per_frame=1, require_female=bool(require_female),
    )
    if not samples:
        return False

    vec, used = compute_centroid_from_samples(samples=samples, target_faces=target_faces)
    if not vec:
        return False

    blob = float_list_to_bytes(vec)
    if row is None:
        row = MovieFaceEmbedding(
            movie_id=movie.id, model_name=model_name, dim=len(vec),
            vector=blob, sample_face_count=int(used),
        )
    else:
        row.model_name = model_name
        row.dim = len(vec)
        row.vector = blob
        row.sample_face_count = int(used)
    session.add(row)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Movie CLIP embedding upsert (used by actress pipeline)
# ---------------------------------------------------------------------------

def _upsert_movie_embedding(session: Session, movie: Movie, model_name: str, frame_count: int = 12) -> bool:
    if not movie.id or not movie.path or not os.path.exists(movie.path):
        return False

    images = sample_video_frames(movie.path, count=frame_count)
    if not images:
        return False
    try:
        vec = get_image_embedding(images=images, model_name=model_name, batch_size=8)
    finally:
        safe_close_images(images)
    if not vec:
        return False

    row = session.exec(select(MovieEmbedding).where(MovieEmbedding.movie_id == movie.id)).first()
    blob = float_list_to_bytes(vec)
    if row is None:
        row = MovieEmbedding(movie_id=movie.id, model_name=model_name, dim=len(vec), vector=blob)
    else:
        row.model_name = model_name
        row.dim = len(vec)
        row.vector = blob
    session.add(row)
    session.commit()
    return True


# ---------------------------------------------------------------------------
# Actress prototype build / load (CLIP)
# ---------------------------------------------------------------------------

def _rebuild_actress_prototypes(session: Session, model_name: str) -> None:
    import torch  # type: ignore

    movies = session.exec(select(Movie)).all()
    if not movies:
        return

    emb_rows = session.exec(select(MovieEmbedding)).all()
    emb_by_id: dict[int, object] = {}
    for r in emb_rows:
        if not r.movie_id or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        emb_by_id[int(r.movie_id)] = v

    by_name: dict[str, list] = {}
    for m in movies:
        if not m.id or not m.girl_name:
            continue
        names = split_actress_names(m.girl_name)
        if not names:
            continue
        v = emb_by_id.get(int(m.id))
        if v is None:
            continue
        for name in names:
            by_name.setdefault(name, []).append(v)

    if not by_name:
        return

    for name, vecs in by_name.items():
        M = torch.stack(vecs, dim=0)
        centroid = M.mean(dim=0)
        centroid = centroid / centroid.norm().clamp(min=1e-12)
        blob = float_list_to_bytes(centroid.detach().cpu().float().tolist())

        row = session.get(ActressEmbedding, name)
        if row is None:
            row = ActressEmbedding(name=name, model_name=model_name, dim=int(centroid.numel()), vector=blob, sample_count=len(vecs))
        else:
            row.model_name = model_name
            row.dim = int(centroid.numel())
            row.vector = blob
            row.sample_count = len(vecs)
        session.add(row)
        session.commit()


def _rebuild_actress_prototype_for_name(session: Session, model_name: str, name: str) -> None:
    import torch  # type: ignore

    raw = (name or "").strip()
    if not raw:
        return

    parts = split_actress_names(raw)
    if len(parts) > 1:
        for p in parts:
            _rebuild_actress_prototype_for_name(session=session, model_name=model_name, name=p)
        combined = session.get(ActressEmbedding, raw)
        if combined is not None:
            session.delete(combined)
            session.commit()
        return

    name = parts[0] if parts else raw

    movies = [
        m for m in session.exec(select(Movie)).all()
        if m.girl_name and (name in split_actress_names(m.girl_name))
    ]
    if not movies:
        row = session.get(ActressEmbedding, name)
        if row is not None:
            session.delete(row)
            session.commit()
        return

    emb_rows = session.exec(select(MovieEmbedding).where(MovieEmbedding.model_name == model_name)).all()
    emb_by_id: dict[int, object] = {}
    for r in emb_rows:
        if not r.movie_id or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        emb_by_id[int(r.movie_id)] = v

    vecs = []
    for m in movies:
        if not m.id:
            continue
        v = emb_by_id.get(int(m.id))
        if v is not None:
            vecs.append(v)

    if not vecs:
        row = session.get(ActressEmbedding, name)
        if row is not None:
            session.delete(row)
            session.commit()
        return

    M = torch.stack(vecs, dim=0)
    centroid = M.mean(dim=0)
    centroid = centroid / centroid.norm().clamp(min=1e-12)
    blob = float_list_to_bytes(centroid.detach().cpu().float().tolist())

    row = session.get(ActressEmbedding, name)
    if row is None:
        row = ActressEmbedding(name=name, model_name=model_name, dim=int(centroid.numel()), vector=blob, sample_count=len(vecs))
    else:
        row.model_name = model_name
        row.dim = int(centroid.numel())
        row.vector = blob
        row.sample_count = len(vecs)
    session.add(row)
    session.commit()


def _load_actress_index(session: Session, model_name: str) -> dict:
    import torch  # type: ignore

    rows = session.exec(select(ActressEmbedding).where(ActressEmbedding.model_name == model_name)).all()
    if not rows:
        return {"names": [], "matrix": None}

    names: List[str] = []
    mats = []
    for r in rows:
        if not r.name or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        names.append(str(r.name))
        mats.append(v)

    if not mats:
        return {"names": [], "matrix": None}

    return {"names": names, "matrix": torch.stack(mats, dim=0)}


# ---------------------------------------------------------------------------
# Actress face prototype build / load
# ---------------------------------------------------------------------------

def _rebuild_actress_face_prototypes(
    session: Session, model_name: str = "insightface-buffalo_l",
    target_faces: int = 20, max_frames: int = 96,
) -> None:
    import torch  # type: ignore

    movies = session.exec(select(Movie)).all()
    if not movies:
        return

    for m in movies:
        if not m.id or not m.path or not os.path.exists(m.path):
            continue
        if not split_actress_names(m.girl_name):
            continue
        try:
            _upsert_movie_face_embedding(
                session=session, movie=m, target_faces=target_faces, max_frames=max_frames,
                force=False, require_female=True, model_name=model_name,
            )
        except Exception:
            continue

    face_rows = session.exec(select(MovieFaceEmbedding).where(MovieFaceEmbedding.model_name == model_name)).all()
    face_by_id: dict[int, object] = {}
    for r in face_rows:
        if not r.movie_id or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        face_by_id[int(r.movie_id)] = v

    by_name: dict[str, list] = {}
    for m in movies:
        if not m.id:
            continue
        names = split_actress_names(m.girl_name)
        if not names:
            continue
        v = face_by_id.get(int(m.id))
        if v is None:
            continue
        for name in names:
            by_name.setdefault(name, []).append(v)

    if not by_name:
        return

    existing = session.exec(select(ActressFaceEmbedding)).all()
    for row in existing:
        if row and row.name and row.name not in by_name:
            try:
                session.delete(row)
            except Exception:
                pass
    session.commit()

    for name, vecs in by_name.items():
        M = torch.stack(vecs, dim=0)
        centroid = M.mean(dim=0)
        centroid = centroid / centroid.norm().clamp(min=1e-12)
        blob = float_list_to_bytes(centroid.detach().cpu().float().tolist())

        row = session.get(ActressFaceEmbedding, name)
        if row is None:
            row = ActressFaceEmbedding(name=name, model_name=model_name, dim=int(centroid.numel()), vector=blob, sample_count=len(vecs))
        else:
            row.model_name = model_name
            row.dim = int(centroid.numel())
            row.vector = blob
            row.sample_count = len(vecs)
        session.add(row)
        session.commit()


def _rebuild_actress_face_prototype_for_name(
    session: Session, name: str, model_name: str = "insightface-buffalo_l",
    target_faces: int = 20, max_frames: int = 96,
) -> None:
    import torch  # type: ignore

    raw = (name or "").strip()
    if not raw:
        return

    parts = split_actress_names(raw)
    if len(parts) > 1:
        for p in parts:
            _rebuild_actress_face_prototype_for_name(
                session=session, name=p, model_name=model_name,
                target_faces=target_faces, max_frames=max_frames,
            )
        combined = session.get(ActressFaceEmbedding, raw)
        if combined is not None:
            session.delete(combined)
            session.commit()
        return

    name = parts[0] if parts else raw

    movies = [
        m for m in session.exec(select(Movie)).all()
        if m.id and m.path and os.path.exists(m.path) and m.girl_name and (name in split_actress_names(m.girl_name))
    ]
    if not movies:
        row = session.get(ActressFaceEmbedding, name)
        if row is not None:
            session.delete(row)
            session.commit()
        return

    for m in movies:
        try:
            _upsert_movie_face_embedding(
                session=session, movie=m, target_faces=target_faces, max_frames=max_frames,
                force=False, require_female=True, model_name=model_name,
            )
        except Exception:
            continue

    face_rows = session.exec(select(MovieFaceEmbedding).where(MovieFaceEmbedding.model_name == model_name)).all()
    face_by_id: dict[int, object] = {}
    for r in face_rows:
        if not r.movie_id or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        face_by_id[int(r.movie_id)] = v

    vecs = []
    for m in movies:
        v = face_by_id.get(int(m.id))
        if v is not None:
            vecs.append(v)

    if not vecs:
        row = session.get(ActressFaceEmbedding, name)
        if row is not None:
            session.delete(row)
            session.commit()
        return

    M = torch.stack(vecs, dim=0)
    centroid = M.mean(dim=0)
    centroid = centroid / centroid.norm().clamp(min=1e-12)
    blob = float_list_to_bytes(centroid.detach().cpu().float().tolist())

    row = session.get(ActressFaceEmbedding, name)
    if row is None:
        row = ActressFaceEmbedding(name=name, model_name=model_name, dim=int(centroid.numel()), vector=blob, sample_count=len(vecs))
    else:
        row.model_name = model_name
        row.dim = int(centroid.numel())
        row.vector = blob
        row.sample_count = len(vecs)
    session.add(row)
    session.commit()


def _load_actress_face_index(session: Session, model_name: str = "insightface-buffalo_l") -> dict:
    import torch  # type: ignore

    rows = session.exec(select(ActressFaceEmbedding).where(ActressFaceEmbedding.model_name == model_name)).all()
    if not rows:
        return {"names": [], "matrix": None}

    names: List[str] = []
    mats = []
    for r in rows:
        if not r.name or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        names.append(str(r.name))
        mats.append(v)

    if not mats:
        return {"names": [], "matrix": None}

    return {"names": names, "matrix": torch.stack(mats, dim=0)}


def _choose_actress_names_from_face_samples(
    face_samples: List[object], actress_index: dict,
    threshold: float, top_k: int = 3, within_best: float = 0.08,
) -> List[str]:
    import torch  # type: ignore

    names: List[str] = actress_index.get("names") or []
    matrix = actress_index.get("matrix")
    if not names or matrix is None or not face_samples:
        return []

    score_sum: dict[str, float] = {}
    count: dict[str, int] = {}
    best_score: dict[str, float] = {}

    for s in face_samples:
        emb = getattr(s, "embedding", None)
        if emb is None:
            continue
        q = torch.tensor(emb, dtype=torch.float32)
        q = q / q.norm().clamp(min=1e-12)
        sims = (matrix @ q).cpu()
        best_val, best_idx = torch.max(sims, dim=0)
        val = float(best_val)
        if val < float(threshold):
            continue
        name = names[int(best_idx)]
        score_sum[name] = float(score_sum.get(name, 0.0) + val)
        count[name] = int(count.get(name, 0) + 1)
        best_score[name] = max(float(best_score.get(name, 0.0)), val)

    if not score_sum:
        return []

    ranked = sorted(score_sum.items(), key=lambda x: (x[1], best_score.get(x[0], 0.0)), reverse=True)
    best_name, best_total = ranked[0]
    best_avg = float(best_total) / max(1, int(count.get(best_name, 1)))

    out: List[str] = []
    for name, total in ranked[: max(1, int(top_k))]:
        avg = float(total) / max(1, int(count.get(name, 1)))
        if avg < float(threshold):
            continue
        if avg < (best_avg - float(within_best)):
            continue
        out.append(name)
    return out


# ---------------------------------------------------------------------------
# Public helper for movie_service to call on manual actress update
# ---------------------------------------------------------------------------

def rebuild_prototypes_for_movie_update(session: Session, movie: Movie, old_name: str) -> None:
    model_name = "openai/clip-vit-large-patch14"
    _upsert_movie_embedding(session=session, movie=movie, model_name=model_name, frame_count=12)
    new_name = (movie.girl_name or "").strip()
    if old_name and old_name != new_name:
        _rebuild_actress_prototype_for_name(session=session, model_name=model_name, name=old_name)
    if new_name:
        _rebuild_actress_prototype_for_name(session=session, model_name=model_name, name=new_name)

    # Face embeddings
    try:
        _upsert_movie_face_embedding(
            session=session, movie=movie, target_faces=20, max_frames=96,
            force=True, require_female=True, model_name="insightface-buffalo_l",
        )
        if old_name and old_name != new_name:
            _rebuild_actress_face_prototype_for_name(
                session=session, name=old_name, model_name="insightface-buffalo_l",
                target_faces=20, max_frames=96,
            )
        if new_name:
            _rebuild_actress_face_prototype_for_name(
                session=session, name=new_name, model_name="insightface-buffalo_l",
                target_faces=20, max_frames=96,
            )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Batch auto-actress
# ---------------------------------------------------------------------------

def auto_fill_actress_task(
    threshold: float = 0.28,
    frame_count: int = 12,
    force: bool = False,
    use_web: bool = True,
    use_face: bool = True,
    face_threshold: float = 0.35,
    face_target_faces: int = 20,
    face_max_frames: int = 96,
    face_top_k: int = 3,
    model_name: str = "openai/clip-vit-large-patch14",
) -> None:
    sm = StatusManager.get()
    status = sm.auto_actress
    if status.is_running:
        return

    status.start(filled=0, skipped=0, web_filled=0, face_filled=0, model_filled=0)

    try:
        with Session(engine) as session:
            candidates = session.exec(select(Movie)).all()
            to_process: List[Movie] = []
            for m in candidates:
                if not m.id or not m.path or not os.path.exists(m.path):
                    continue
                has_name = bool((m.girl_name or "").strip())
                if (not has_name) or force:
                    to_process.append(m)

            status.total = len(to_process)
            logger.info(
                "event=auto_actress.batch_start total=%d force=%s use_web=%s use_face=%s",
                len(to_process), str(bool(force)).lower(), str(bool(use_web)).lower(), str(bool(use_face)).lower(),
            )
            if not to_process:
                status.details = "No movies require actress fill"
                return

            # Pass 1: web scrape
            if use_web:
                try:
                    from backend.utils.javbus_scraper import fetch_actress_names_by_code
                except Exception:
                    fetch_actress_names_by_code = None  # type: ignore

                if fetch_actress_names_by_code:
                    for idx, movie in enumerate(to_process):
                        if status.stop_requested:
                            status.details = "Stopped by user"
                            break
                        status.current = idx + 1
                        status.details = f"Fetching (web): {os.path.basename(movie.path or '')}"
                        has_name = bool((movie.girl_name or "").strip())
                        if has_name and not force:
                            continue
                        code = (getattr(movie, "designation", "") or "").strip()
                        if not code or code.upper() == "UNKNOWN":
                            continue
                        try:
                            names = fetch_actress_names_by_code(code)
                        except Exception:
                            continue
                        if names:
                            movie.girl_name = ", ".join(names[:3])
                            session.add(movie)
                            session.commit()
                            status.filled += 1
                            status.web_filled += 1

                    to_process = [m for m in to_process if force or not bool((m.girl_name or "").strip())]

            # Pass 2: face embedding
            if status.stop_requested:
                status.details = "Stopped by user"
                return
            remaining_for_clip: List[Movie] = list(to_process)
            if use_face and remaining_for_clip:
                face_index = None
                try:
                    _rebuild_actress_face_prototypes(session=session, model_name="insightface-buffalo_l", target_faces=face_target_faces, max_frames=face_max_frames)
                    face_index = _load_actress_face_index(session=session, model_name="insightface-buffalo_l")
                except Exception as e:
                    face_index = None
                    logger.warning("event=auto_actress.face_unavailable err=%s", str(e))

                if face_index and (face_index.get("matrix") is not None) and (face_index.get("names") or []):
                    effective_face_threshold = float(max(float(face_threshold), 0.35))
                    still_missing: List[Movie] = []
                    for idx, movie in enumerate(remaining_for_clip):
                        if status.stop_requested:
                            status.details = "Stopped by user"
                            break
                        status.current = idx + 1
                        status.details = f"Processing (face): {os.path.basename(movie.path or '')}"

                        try:
                            samples, _frames = _extract_face_samples_from_video(
                                video_path=movie.path, target_faces=face_target_faces,
                                max_frames=face_max_frames, initial_frames=min(12, face_max_frames),
                                max_faces_per_frame=1, require_female=True,
                            )
                        except Exception:
                            still_missing.append(movie)
                            continue

                        chosen_names = _choose_actress_names_from_face_samples(
                            face_samples=samples, actress_index=face_index,
                            threshold=effective_face_threshold, top_k=face_top_k,
                        )
                        if not chosen_names:
                            still_missing.append(movie)
                            continue

                        movie.girl_name = ", ".join(chosen_names[: max(1, int(face_top_k))])
                        session.add(movie)
                        session.commit()
                        status.filled += 1
                        status.face_filled += 1

                    remaining_for_clip = still_missing

            # Build CLIP embeddings and prototypes
            if status.stop_requested:
                status.details = "Stopped by user"
                return
            for m in session.exec(select(Movie)).all():
                if not m.girl_name or not str(m.girl_name).strip():
                    continue
                _upsert_movie_embedding(session=session, movie=m, model_name=model_name, frame_count=frame_count)

            _rebuild_actress_prototypes(session=session, model_name=model_name)
            actress_index = _load_actress_index(session=session, model_name=model_name)

            names = actress_index.get("names") or []
            matrix = actress_index.get("matrix")
            if matrix is None or not names:
                status.details = "No actress prototypes available"
                return

            import torch  # type: ignore

            # Pass 3: CLIP embedding
            if status.stop_requested:
                status.details = "Stopped by user"
                return
            for idx, movie in enumerate(remaining_for_clip):
                if status.stop_requested:
                    status.details = "Stopped by user"
                    break
                status.current = idx + 1
                status.details = f"Processing (model): {os.path.basename(movie.path or '')}"

                images = sample_video_frames(movie.path, count=frame_count)
                if not images:
                    status.skipped += 1
                    continue
                try:
                    vec = get_image_embedding(images=images, model_name=model_name, batch_size=8)
                finally:
                    safe_close_images(images)
                if not vec:
                    status.skipped += 1
                    continue

                q = torch.tensor(vec, dtype=torch.float32)
                q = q / q.norm().clamp(min=1e-12)
                sims = (matrix @ q).cpu()
                best_val, best_idx = torch.max(sims, dim=0)
                if float(best_val) < float(threshold):
                    status.skipped += 1
                    continue

                chosen = names[int(best_idx)]
                movie.girl_name = chosen
                session.add(movie)
                session.commit()
                status.filled += 1
                status.model_filled += 1

            if status.stop_requested:
                status.details = "Stopped by user"
            else:
                status.details = (
                    f"Completed (filled {status.filled} "
                    f"[web {status.web_filled}, face {status.face_filled}, model {status.model_filled}], "
                    f"skipped {status.skipped})"
                )
            logger.info(
                "event=auto_actress.batch_done filled=%d web=%d face=%d clip=%d skipped=%d",
                status.filled, status.web_filled, status.face_filled, status.model_filled, status.skipped,
            )
    except Exception as e:
        status.details = f"Error: {e}"
        logger.exception("event=auto_actress.batch_error err=%s", str(e))
    finally:
        status.is_running = False


# ---------------------------------------------------------------------------
# Single-movie auto-actress
# ---------------------------------------------------------------------------

def auto_fill_actress_single_task(
    movie_id: int,
    threshold: float = 0.28,
    frame_count: int = 12,
    force: bool = False,
    use_web: bool = True,
    use_face: bool = True,
    face_threshold: float = 0.35,
    face_target_faces: int = 20,
    face_max_frames: int = 96,
    face_top_k: int = 3,
    model_name: str = "openai/clip-vit-large-patch14",
) -> None:
    sm = StatusManager.get()
    sm.auto_actress_items[movie_id] = {"is_running": True, "ok": False, "details": "Starting...", "chosen": ""}

    try:
        logger.info(
            "event=auto_actress.single_start movie_id=%s force=%s use_web=%s use_face=%s",
            str(movie_id), str(bool(force)).lower(), str(bool(use_web)).lower(), str(bool(use_face)).lower(),
        )
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            if not movie or not movie.path:
                sm.auto_actress_items[movie_id].update({"details": "Movie not found"})
                return
            if not os.path.exists(movie.path):
                sm.auto_actress_items[movie_id].update({"details": "Video file not found"})
                return
            if (movie.girl_name and movie.girl_name.strip()) and not force:
                sm.auto_actress_items[movie_id].update({"ok": True, "details": "Already has actress", "chosen": movie.girl_name})
                return

            # Web fetch
            if use_web:
                code = (getattr(movie, "designation", "") or "").strip()
                if code and code.upper() != "UNKNOWN":
                    try:
                        from backend.utils.javbus_scraper import fetch_actress_names_by_code
                        names = fetch_actress_names_by_code(code)
                    except Exception:
                        names = []
                    if names:
                        chosen = ", ".join(names[:3])
                        movie.girl_name = chosen
                        session.add(movie)
                        session.commit()
                        session.refresh(movie)
                        sm.auto_actress_items[movie_id].update({"ok": True, "details": "Completed (web)", "chosen": chosen})
                        return

            # Face embedding
            if use_face:
                try:
                    _rebuild_actress_face_prototypes(session=session, model_name="insightface-buffalo_l", target_faces=face_target_faces, max_frames=face_max_frames)
                    face_index = _load_actress_face_index(session=session, model_name="insightface-buffalo_l")
                except Exception:
                    face_index = None

                if face_index and (face_index.get("matrix") is not None) and (face_index.get("names") or []):
                    sm.auto_actress_items[movie_id].update({"details": "Processing (face)..."})
                    try:
                        samples, _frames = _extract_face_samples_from_video(
                            video_path=movie.path, target_faces=face_target_faces,
                            max_frames=face_max_frames, initial_frames=min(12, face_max_frames),
                            max_faces_per_frame=1, require_female=True,
                        )
                        chosen_names = _choose_actress_names_from_face_samples(
                            face_samples=samples, actress_index=face_index,
                            threshold=float(max(float(face_threshold), 0.35)), top_k=face_top_k,
                        )
                    except Exception:
                        chosen_names = []

                    if chosen_names:
                        chosen = ", ".join(chosen_names[: max(1, int(face_top_k))])
                        movie.girl_name = chosen
                        session.add(movie)
                        session.commit()
                        session.refresh(movie)
                        sm.auto_actress_items[movie_id].update({"ok": True, "details": "Completed (face)", "chosen": chosen})
                        return

            # CLIP fallback
            for m in session.exec(select(Movie)).all():
                if not m.girl_name or not str(m.girl_name).strip():
                    continue
                _upsert_movie_embedding(session=session, movie=m, model_name=model_name, frame_count=frame_count)

            _rebuild_actress_prototypes(session=session, model_name=model_name)
            actress_index = _load_actress_index(session=session, model_name=model_name)
            names = actress_index.get("names") or []
            matrix = actress_index.get("matrix")
            if matrix is None or not names:
                sm.auto_actress_items[movie_id].update({"details": "No actress prototypes available"})
                return

            images = sample_video_frames(movie.path, count=frame_count)
            if not images:
                sm.auto_actress_items[movie_id].update({"details": "No frames extracted"})
                return
            try:
                vec = get_image_embedding(images=images, model_name=model_name, batch_size=8)
            finally:
                safe_close_images(images)
            if not vec:
                sm.auto_actress_items[movie_id].update({"details": "Embedding failed"})
                return

            import torch  # type: ignore
            q = torch.tensor(vec, dtype=torch.float32)
            q = q / q.norm().clamp(min=1e-12)
            sims = (matrix @ q).cpu()
            best_val, best_idx = torch.max(sims, dim=0)
            if float(best_val) < float(threshold):
                sm.auto_actress_items[movie_id].update({"ok": True, "details": "No confident match"})
                return

            chosen = names[int(best_idx)]
            movie.girl_name = chosen
            session.add(movie)
            session.commit()
            session.refresh(movie)
            sm.auto_actress_items[movie_id].update({"ok": True, "details": "Completed", "chosen": chosen})
    except Exception as e:
        sm.auto_actress_items[movie_id].update({"details": f"Error: {e}"})
        logger.exception("event=auto_actress.single_error movie_id=%s err=%s", str(movie_id), str(e))
    finally:
        sm.auto_actress_items[movie_id]["is_running"] = False
