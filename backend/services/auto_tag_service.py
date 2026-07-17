"""
CLIP-based automatic movie tagging — batch and single-movie.
"""

import logging
import os
from typing import List

from sqlmodel import Session, col, select

from backend.database import engine
from backend.models import Movie, MovieEmbedding, MovieTagLink, Tag
from backend.services.embedding_utils import (
    bytes_to_float_tensor,
    float_list_to_bytes,
    safe_close_images,
)
from backend.services.status_manager import StatusManager
from backend.utils.video import sample_video_frames
from backend.clip_poc.clip_infer import get_image_embedding, get_image_label_probs

logger = logging.getLogger("moviegentleman.auto_tag")


# ---------------------------------------------------------------------------
# Tag-memory helpers
# ---------------------------------------------------------------------------

def _build_tag_memory_embeddings(session: Session, model_name: str, frame_count: int = 12) -> None:
    _build_movie_embeddings_for_manual(session=session, model_name=model_name, frame_count=frame_count, require_tags=True)


def _build_movie_embeddings_for_manual(
    session: Session, model_name: str, frame_count: int = 12, require_tags: bool = False,
) -> None:
    movies = session.exec(select(Movie).where(Movie.feel > 0)).all()
    if not movies:
        return

    existing_ids = session.exec(select(MovieEmbedding.movie_id)).all()
    existing_set = {int(x) for x in existing_ids if x is not None}

    for movie in movies:
        if not movie.id or movie.id in existing_set:
            continue
        if not movie.path or not os.path.exists(movie.path):
            continue
        if require_tags and (not movie.tags):
            continue

        images = sample_video_frames(movie.path, count=frame_count)
        if not images:
            continue
        try:
            vec = get_image_embedding(images=images, model_name=model_name, batch_size=8)
        finally:
            safe_close_images(images)
        if not vec:
            continue

        emb = MovieEmbedding(
            movie_id=movie.id,
            model_name=model_name,
            dim=len(vec),
            vector=float_list_to_bytes(vec),
        )
        session.add(emb)
        session.commit()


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


def _load_tag_memory_index(session: Session, model_name: str) -> dict:
    import torch  # type: ignore

    rows = session.exec(select(MovieEmbedding).where(MovieEmbedding.model_name == model_name)).all()
    if not rows:
        return {"movie_ids": [], "matrix": None, "tags_by_movie": {}}

    movie_ids: List[int] = []
    mats = []
    for r in rows:
        if not r.movie_id or not r.vector or not r.dim:
            continue
        v = bytes_to_float_tensor(r.vector)
        if v.numel() != int(r.dim):
            continue
        v = v / v.norm().clamp(min=1e-12)
        movie_ids.append(int(r.movie_id))
        mats.append(v)

    if not mats:
        return {"movie_ids": [], "matrix": None, "tags_by_movie": {}}

    matrix = torch.stack(mats, dim=0)

    tags_by_movie: dict[int, List[int]] = {}
    for mid in movie_ids:
        m = session.get(Movie, mid)
        if not m or not m.tags:
            continue
        tag_ids = [int(t.id) for t in m.tags if t.id is not None]
        if tag_ids:
            tags_by_movie[mid] = tag_ids

    return {"movie_ids": movie_ids, "matrix": matrix, "tags_by_movie": tags_by_movie}


def _suggest_tags_from_memory_index(
    session: Session,
    images,
    memory_index: dict,
    top_k: int,
    min_sim: float = 0.22,
    neighbor_k: int = 25,
) -> List[Tag]:
    import torch  # type: ignore

    movie_ids: List[int] = memory_index.get("movie_ids") or []
    matrix = memory_index.get("matrix")
    tags_by_movie: dict[int, List[int]] = memory_index.get("tags_by_movie") or {}
    if matrix is None or not movie_ids or not tags_by_movie:
        return []

    vec = get_image_embedding(images=list(images), model_name="openai/clip-vit-large-patch14", batch_size=8)
    if not vec:
        return []
    q = torch.tensor(vec, dtype=torch.float32)
    q = q / q.norm().clamp(min=1e-12)

    sims = (matrix @ q).cpu()
    k = min(neighbor_k, sims.numel())
    if k <= 0:
        return []
    top_vals, top_idx = torch.topk(sims, k=k)

    tag_scores: dict[int, float] = {}
    for sim, idx in zip(top_vals.tolist(), top_idx.tolist()):
        if float(sim) < float(min_sim):
            continue
        mid = movie_ids[int(idx)]
        for tid in tags_by_movie.get(mid, []):
            tag_scores[int(tid)] = float(tag_scores.get(int(tid), 0.0) + float(sim))

    if not tag_scores:
        return []
    ranked = sorted(tag_scores.items(), key=lambda x: x[1], reverse=True)[: max(1, int(top_k))]
    out: List[Tag] = []
    for tid, _score in ranked:
        t = session.get(Tag, int(tid))
        if t is not None:
            out.append(t)
    return out


# ---------------------------------------------------------------------------
# Batch auto-tag
# ---------------------------------------------------------------------------

def _movies_to_auto_tag(session: Session, force: bool, include_zero_rating: bool) -> List[Movie]:
    candidates: List[Movie] = []
    if force:
        candidates = session.exec(select(Movie)).all()
    else:
        linked_ids = (
            select(MovieTagLink.movie_id)
            .where(col(MovieTagLink.movie_id).is_not(None))
            .distinct()
        )
        linked_ids = session.exec(linked_ids).all()
        candidates = session.exec(select(Movie).where(~Movie.id.in_(linked_ids))).all()

        if include_zero_rating:
            zero_rating = session.exec(select(Movie).where(Movie.feel == 0)).all()
            candidates = candidates + zero_rating

    to_process: List[Movie] = []
    seen_ids: set = set()
    for movie in candidates:
        if not movie.id or movie.id in seen_ids:
            continue
        seen_ids.add(movie.id)
        if not movie.path or not os.path.exists(movie.path):
            continue
        to_process.append(movie)
    return to_process


def auto_tag_movies_task(
    force: bool = False,
    top_k: int = 5,
    threshold: float = 0.2,
    frame_count: int = 30,
    retry_zero_rating: bool = False,
) -> None:
    sm = StatusManager.get()
    status = sm.auto_tag
    if status.is_running:
        return

    status.start()

    try:
        logger.info(
            "event=auto_tag.batch_start force=%s top_k=%d threshold=%s frame_count=%d retry_zero_rating=%s",
            str(bool(force)).lower(), int(top_k), str(float(threshold)), int(frame_count),
            str(bool(retry_zero_rating)).lower(),
        )
        with Session(engine) as session:
            _build_tag_memory_embeddings(session=session, model_name="openai/clip-vit-large-patch14", frame_count=30)
            memory_index = _load_tag_memory_index(session=session, model_name="openai/clip-vit-large-patch14")

            labels = [t.name for t in session.exec(select(Tag)).all()]
            if not labels:
                status.details = "No tags in DB to use as labels"
                return

            to_process = _movies_to_auto_tag(session, force, include_zero_rating=retry_zero_rating and not force)
            status.total = len(to_process)
            if not to_process:
                status.details = "No videos require auto-tagging"
                logger.info("event=auto_tag.batch_skip reason=none_required")
                return

            used_memory = 0
            used_zeroshot = 0
            used_retry = 0
            tagged_movies = 0

            for idx, movie in enumerate(to_process):
                if status.stop_requested:
                    status.details = "Stopped by user"
                    logger.info("event=auto_tag.batch_stop reason=user_request")
                    break
                status.current = idx + 1
                basename = os.path.basename(movie.path or "")

                attempts = 2 if (retry_zero_rating and (movie.feel or 0) == 0) else 1
                if attempts == 2:
                    used_retry += 1
                before_tag_ids = {t.id for t in (movie.tags or []) if t.id is not None}

                for attempt in range(attempts):
                    if status.stop_requested:
                        status.details = "Stopped by user"
                        break
                    status.details = (
                        f"Retrying (rating=0): {basename}" if attempt == 1 else f"Processing: {basename}"
                    )

                    images = sample_video_frames(movie.path, count=frame_count)
                    if not images:
                        break

                    try:
                        suggested = _suggest_tags_from_memory_index(
                            session=session, images=images, memory_index=memory_index,
                            top_k=top_k, min_sim=0.22,
                        )
                        if suggested:
                            used_memory += 1
                            added = 0
                            for tag in suggested:
                                if tag not in movie.tags:
                                    movie.tags.append(tag)
                                    added += 1
                            session.add(movie)
                            session.commit()
                            session.refresh(movie)
                            after_tag_ids = {t.id for t in (movie.tags or []) if t.id is not None}
                            if after_tag_ids != before_tag_ids:
                                if added > 0:
                                    tagged_movies += 1
                                break

                        used_zeroshot += 1
                        probs = get_image_label_probs(images=images, labels=labels)
                    finally:
                        safe_close_images(images)

                    if not probs:
                        if attempt == 0:
                            continue
                        break

                    num_labels = len(labels)
                    max_scores = [0.0] * num_labels
                    for pvec in probs:
                        for j in range(num_labels):
                            s = float(pvec[j])
                            if s > max_scores[j]:
                                max_scores[j] = s

                    ranked = sorted(enumerate(max_scores), key=lambda x: x[1], reverse=True)
                    chosen = [
                        labels[i]
                        for i, score in ranked[: max(1, min(top_k, num_labels))]
                        if score >= threshold
                    ]

                    if not chosen:
                        if attempt == 0:
                            continue
                        break

                    for name in chosen:
                        tag = session.exec(select(Tag).where(Tag.name == name)).first()
                        if tag is None:
                            tag = Tag(name=name)
                            session.add(tag)
                            session.commit()
                            session.refresh(tag)
                        if tag not in movie.tags:
                            movie.tags.append(tag)

                    session.add(movie)
                    session.commit()
                    session.refresh(movie)

                    after_tag_ids = {t.id for t in (movie.tags or []) if t.id is not None}
                    if after_tag_ids != before_tag_ids:
                        tagged_movies += 1
                        break

            if status.stop_requested:
                status.details = "Stopped by user"
            else:
                status.details = "Completed"
            logger.info(
                "event=auto_tag.batch_done total=%d tagged=%d used_retry=%d used_memory=%d used_zeroshot=%d",
                len(to_process), tagged_movies, used_retry, used_memory, used_zeroshot,
            )
    except Exception as e:
        status.details = f"Error: {e}"
        logger.exception("event=auto_tag.batch_error err=%s", str(e))
    finally:
        status.is_running = False


# ---------------------------------------------------------------------------
# Single-movie auto-tag
# ---------------------------------------------------------------------------

def auto_tag_single_movie_task(
    movie_id: int,
    top_k: int = 5,
    threshold: float = 0.2,
    frame_count: int = 30,
    retry_zero_rating: bool = False,
) -> None:
    sm = StatusManager.get()
    sm.auto_tag_items[movie_id] = {
        "is_running": True,
        "ok": False,
        "details": "Starting...",
        "tags_added": 0,
    }

    try:
        logger.info(
            "event=auto_tag.single_start movie_id=%s top_k=%d threshold=%s frame_count=%d retry_zero_rating=%s",
            str(movie_id), int(top_k), str(float(threshold)), int(frame_count),
            str(bool(retry_zero_rating)).lower(),
        )
        with Session(engine) as session:
            movie = session.get(Movie, movie_id)
            if not movie or not movie.path:
                sm.auto_tag_items[movie_id].update({"details": "Movie not found"})
                return
            if not os.path.exists(movie.path):
                sm.auto_tag_items[movie_id].update({"details": "Video file not found"})
                return

            labels = [t.name for t in session.exec(select(Tag)).all()]
            if not labels:
                sm.auto_tag_items[movie_id].update({"details": "No tags in DB to use as labels"})
                return

            _build_tag_memory_embeddings(session=session, model_name="openai/clip-vit-large-patch14", frame_count=30)
            memory_index = _load_tag_memory_index(session=session, model_name="openai/clip-vit-large-patch14")

            basename = os.path.basename(movie.path)
            attempts = 2 if (retry_zero_rating and (movie.feel or 0) == 0) else 1
            before_ids = {t.id for t in (movie.tags or []) if t.id is not None}

            for attempt in range(attempts):
                sm.auto_tag_items[movie_id]["details"] = (
                    f"Retrying (rating=0): {basename}" if attempt == 1 else f"Processing: {basename}"
                )

                images = sample_video_frames(movie.path, count=frame_count)
                if not images:
                    break

                try:
                    suggested = _suggest_tags_from_memory_index(
                        session=session, images=images, memory_index=memory_index,
                        top_k=top_k, min_sim=0.22,
                    )
                    if suggested:
                        added = 0
                        for tag in suggested:
                            if tag not in movie.tags:
                                movie.tags.append(tag)
                                added += 1
                        session.add(movie)
                        session.commit()
                        session.refresh(movie)
                        sm.auto_tag_items[movie_id]["tags_added"] = (
                            int(sm.auto_tag_items[movie_id]["tags_added"]) + added
                        )
                        after_ids = {t.id for t in (movie.tags or []) if t.id is not None}
                        if after_ids != before_ids:
                            break

                    probs = get_image_label_probs(images=images, labels=labels)
                finally:
                    safe_close_images(images)

                if not probs:
                    if attempt == 0:
                        continue
                    break

                num_labels = len(labels)
                max_scores = [0.0] * num_labels
                for pvec in probs:
                    for j in range(num_labels):
                        s = float(pvec[j])
                        if s > max_scores[j]:
                            max_scores[j] = s

                ranked = sorted(enumerate(max_scores), key=lambda x: x[1], reverse=True)
                chosen = [
                    labels[i]
                    for i, score in ranked[: max(1, min(top_k, num_labels))]
                    if score >= threshold
                ]

                if not chosen:
                    if attempt == 0:
                        continue
                    break

                added = 0
                for name in chosen:
                    tag = session.exec(select(Tag).where(Tag.name == name)).first()
                    if tag is None:
                        tag = Tag(name=name)
                        session.add(tag)
                        session.commit()
                        session.refresh(tag)
                    if tag not in movie.tags:
                        movie.tags.append(tag)
                        added += 1

                session.add(movie)
                session.commit()
                session.refresh(movie)
                sm.auto_tag_items[movie_id]["tags_added"] = (
                    int(sm.auto_tag_items[movie_id]["tags_added"]) + added
                )

                after_ids = {t.id for t in (movie.tags or []) if t.id is not None}
                if after_ids != before_ids:
                    break

            sm.auto_tag_items[movie_id].update({"ok": True, "details": "Completed"})
            logger.info(
                "event=auto_tag.single_done movie_id=%s tags_added=%s",
                str(movie_id), str(sm.auto_tag_items[movie_id].get("tags_added", 0)),
            )
    except Exception as e:
        sm.auto_tag_items[movie_id].update({"details": f"Error: {e}"})
        logger.exception("event=auto_tag.single_error movie_id=%s err=%s", str(movie_id), str(e))
    finally:
        sm.auto_tag_items[movie_id]["is_running"] = False
