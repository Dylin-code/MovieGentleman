"""
Movie CRUD, import, search, settings, filename normalisation, and duplicate cleanup.
"""

import json
import logging
import os
import re
from typing import List, Optional, Tuple

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy import func, or_
from sqlmodel import Session, col, delete, select

from backend.models import (
    AppConfig,
    Movie,
    MovieEmbedding,
    MovieFaceEmbedding,
    MovieTagLink,
    Tag,
)
from backend.schemas import VIDEO_EXTENSIONS
from backend.utils.file_utils import normalize_code_from_name, recycle_path, strip_bracketed
from backend.utils.paths import default_ssd_tmp_dir
from backend.utils.text import safe_text as _safe_text

logger = logging.getLogger("moviegentleman.movies")

DEFAULT_SSD_TMP_DIR = default_ssd_tmp_dir()


class MovieService:
    def __init__(self, session: Session) -> None:
        self.session = session

    # -- Query / Read ---------------------------------------------------

    def get_movies(
        self,
        offset: int = 0,
        limit: int = 50,
        q: Optional[str] = None,
        sort_by: str = "newest",
        tags: Optional[List[str]] = None,
    ) -> List[Movie]:
        query = select(Movie)

        if q:
            query = query.where(
                (Movie.filename.contains(q))
                | (Movie.designation.contains(q))
                | (Movie.girl_name.contains(q))
            )

        if tags:
            for tag_name in tags:
                subquery = select(MovieTagLink.movie_id).join(Tag).where(Tag.name == tag_name)
                query = query.where(col(Movie.id).in_(subquery))

        if sort_by == "newest":
            query = query.order_by(Movie.id.desc())
        elif sort_by == "oldest":
            query = query.order_by(Movie.id.asc())
        elif sort_by == "rating":
            query = query.order_by(Movie.feel.desc(), Movie.id.desc())
        elif sort_by == "rating_asc":
            query = query.order_by(col(Movie.feel).is_(None), Movie.feel.asc(), Movie.id.asc())
        elif sort_by == "designation":
            query = query.order_by(Movie.designation.asc())
        elif sort_by == "actress":
            query = query.order_by(Movie.girl_name.asc())

        return self.session.exec(query.offset(offset).limit(limit)).all()

    def get_movie(self, movie_id: int) -> Movie:
        movie = self.session.get(Movie, movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")
        return movie

    # -- Update ---------------------------------------------------------

    def update_rating(self, movie_id: int, feel: int) -> Movie:
        movie = self.session.get(Movie, movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")
        if feel < 0 or feel > 10:
            raise HTTPException(status_code=400, detail="Rating must be between 0 and 10")
        movie.feel = feel
        self.session.add(movie)
        self.session.commit()
        self.session.refresh(movie)
        return movie

    def update_actress(self, movie_id: int, girl_name: Optional[str]) -> Movie:
        movie = self.session.get(Movie, movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")

        old_name = (movie.girl_name or "").strip()
        name = (girl_name or "").strip()
        movie.girl_name = name or None
        self.session.add(movie)
        self.session.commit()
        self.session.refresh(movie)

        # Best-effort prototype rebuild — import deferred to avoid circular deps
        try:
            from backend.services.actress_service import rebuild_prototypes_for_movie_update
            rebuild_prototypes_for_movie_update(self.session, movie, old_name)
        except Exception:
            pass

        return movie

    # -- Delete ---------------------------------------------------------

    def delete_movie(self, movie_id: int, delete_file: bool = True) -> dict:
        movie = self.session.get(Movie, movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="Movie not found")

        path = movie.path
        base = os.path.splitext(path)[0] if path else ""

        self.session.exec(delete(MovieTagLink).where(MovieTagLink.movie_id == movie_id))
        self.session.exec(delete(MovieEmbedding).where(MovieEmbedding.movie_id == movie_id))
        self.session.exec(delete(MovieFaceEmbedding).where(MovieFaceEmbedding.movie_id == movie_id))
        self.session.delete(movie)
        self.session.commit()

        deleted_files: List[str] = []
        file_errors: List[str] = []

        # Cached fallback preview frames are keyed by movie id — gone forever
        # once the row is deleted, so drop them regardless of delete_file.
        try:
            from backend.services import preview_cache
            preview_cache.purge_movie(movie_id)
        except Exception:
            pass

        if delete_file and path:
            candidates = [path, base + ".faststart.mp4", base + ".faststart.tmp.mp4"]
            candidates += [base + ".sprite.jpg", base + ".sprite.json"]
            for ext in [".jpg", ".JPG", ".png", ".PNG", ".jpeg", ".JPEG"]:
                candidates.append(base + ext)
            for fpath in candidates:
                if not fpath or not os.path.exists(fpath):
                    continue
                try:
                    recycle_path(fpath)
                    deleted_files.append(fpath)
                except OSError as e:
                    file_errors.append(f"{fpath}: {e}")

        return {
            "ok": True,
            "deleted_file": bool(delete_file),
            "deleted_files": deleted_files,
            "file_errors": file_errors,
        }

    # -- Import ---------------------------------------------------------

    def import_movies(self, directory_path: str) -> Tuple[int, int, List[str], List[str]]:
        """
        Walk *directory_path* and import new video files.
        Returns (added_count, skipped_count, errors, added_paths).
        """
        directory_path = os.path.normpath(directory_path or "")
        if not os.path.isdir(directory_path):
            raise HTTPException(status_code=400, detail="Invalid directory path")

        added_count = 0
        skipped_count = 0
        errors: List[str] = []
        added_paths: List[str] = []

        designation_pattern = re.compile(r'([A-Za-z]{2,6}-\d{3,5})')

        for root, _dirs, files in os.walk(directory_path):
            for file in files:
                ext = os.path.splitext(file)[1].lower()
                if ext not in VIDEO_EXTENSIONS:
                    continue
                full_path = os.path.normpath(os.path.join(root, file))
                alt_full_path = full_path.replace("\\", "/")
                existing = self.session.exec(
                    select(Movie).where((Movie.path == full_path) | (Movie.path == alt_full_path))
                ).first()
                if existing:
                    skipped_count += 1
                    continue
                designation_match = designation_pattern.search(file)
                designation = designation_match.group(1).upper() if designation_match else "UNKNOWN"
                try:
                    new_movie = Movie(filename=file, path=full_path, designation=designation)
                    self.session.add(new_movie)
                    added_count += 1
                    added_paths.append(full_path)
                except Exception as e:
                    errors.append(f"{file}: {str(e)}")

        try:
            self.session.commit()
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Database commit failed: {str(e)}")

        return added_count, skipped_count, errors, added_paths

    # -- Cleanup / Normalise -------------------------------------------

    def cleanup_duplicates(self, dry_run: bool = False) -> dict:
        suffixes = [".faststart.mp4", ".optimized.mp4"]
        conditions = []
        for suffix in suffixes:
            like = f"%{suffix}"
            conditions.append(func.lower(Movie.path).like(like))
            conditions.append(func.lower(Movie.filename).like(like))

        targets = self.session.exec(select(Movie).where(or_(*conditions))).all()
        deleted_ids: List[int] = []

        if not dry_run:
            for movie in targets:
                if not movie.id:
                    continue
                self.session.exec(delete(MovieTagLink).where(MovieTagLink.movie_id == movie.id))
                self.session.exec(delete(MovieEmbedding).where(MovieEmbedding.movie_id == movie.id))
                self.session.exec(delete(MovieFaceEmbedding).where(MovieFaceEmbedding.movie_id == movie.id))
                self.session.delete(movie)
                deleted_ids.append(movie.id)
            self.session.commit()

        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "found": len(targets),
            "deleted": len(deleted_ids),
            "suffixes": suffixes,
        }

    def normalize_filenames(self, dry_run: bool = False, tag_name: Optional[str] = None):
        try:
            movie_query = select(Movie)
            if tag_name:
                movie_query = (
                    movie_query.join(MovieTagLink)
                    .join(Tag)
                    .where(Tag.name == tag_name)
                    .distinct()
                )
            movies = self.session.exec(movie_query).all()
            results = {
                "ok": True,
                "dry_run": bool(dry_run),
                "processed": 0,
                "renamed": 0,
                "skipped": 0,
                "errors": 0,
                "details": [],
            }

            def _pick_unique_path(dir_path: str, stem: str, ext: str, original_path: str) -> Tuple[str, str]:
                candidate_name = f"{stem}{ext.lower()}"
                candidate_path = os.path.join(dir_path, candidate_name)
                if not os.path.exists(candidate_path):
                    return candidate_name, candidate_path
                if os.path.normcase(candidate_path) == os.path.normcase(original_path):
                    return candidate_name, candidate_path
                index = 1
                while True:
                    candidate_name = f"{stem} ({index}){ext.lower()}"
                    candidate_path = os.path.join(dir_path, candidate_name)
                    if not os.path.exists(candidate_path):
                        return candidate_name, candidate_path
                    index += 1

            for movie in movies:
                if not movie.path:
                    results["skipped"] += 1
                    continue
                path = movie.path
                if not os.path.exists(path):
                    results["skipped"] += 1
                    continue
                base = os.path.basename(path)
                stem, ext = os.path.splitext(base)
                code = normalize_code_from_name(stem)
                if code:
                    new_stem = code
                else:
                    cleaned = strip_bracketed(stem)
                    if not cleaned:
                        results["skipped"] += 1
                        continue
                    new_stem = cleaned

                dir_path = os.path.dirname(path)
                new_name, new_path = _pick_unique_path(dir_path, new_stem, ext, path)
                if os.path.normcase(new_path) == os.path.normcase(path):
                    if code and movie.designation != code:
                        movie.designation = code
                        if not dry_run:
                            self.session.add(movie)
                    results["processed"] += 1
                    results["skipped"] += 1
                    continue

                results["processed"] += 1
                results["renamed"] += 1
                results["details"].append({"id": movie.id, "from": _safe_text(path), "to": _safe_text(new_path)})
                if dry_run:
                    continue
                try:
                    os.replace(path, new_path)
                    movie.path = new_path
                    movie.filename = new_name
                    if code:
                        movie.designation = code
                    self.session.add(movie)
                except OSError as e:
                    results["errors"] += 1
                    results["details"].append({"id": movie.id, "path": _safe_text(path), "error": _safe_text(str(e))})

            if not dry_run:
                self.session.commit()
            return Response(content=json.dumps(results, ensure_ascii=True), media_type="application/json")
        except Exception as e:
            error_payload = {"ok": False, "error": _safe_text(str(e))}
            return Response(
                content=json.dumps(error_payload, ensure_ascii=True),
                media_type="application/json",
                status_code=500,
            )

    def normalize_undo_suffix(self):
        try:
            movies = self.session.exec(select(Movie)).all()
            results = {
                "ok": True,
                "processed": 0,
                "renamed": 0,
                "skipped": 0,
                "errors": 0,
                "details": [],
            }

            for movie in movies:
                if not movie.path:
                    results["skipped"] += 1
                    continue
                path = movie.path
                if not os.path.exists(path):
                    results["skipped"] += 1
                    continue
                base = os.path.basename(path)
                stem, ext = os.path.splitext(base)
                match = re.match(r"^(.*)\s\((\d+)\)$", stem)
                if not match:
                    results["skipped"] += 1
                    continue
                new_stem = match.group(1).strip()
                if not new_stem:
                    results["skipped"] += 1
                    continue
                new_name = f"{new_stem}{ext.lower()}"
                new_path = os.path.join(os.path.dirname(path), new_name)
                if os.path.normcase(new_path) == os.path.normcase(path):
                    results["skipped"] += 1
                    continue
                if os.path.exists(new_path):
                    results["errors"] += 1
                    results["details"].append({"id": movie.id, "path": _safe_text(path), "error": "Target exists"})
                    continue

                results["processed"] += 1
                results["renamed"] += 1
                results["details"].append({"id": movie.id, "from": _safe_text(path), "to": _safe_text(new_path)})
                try:
                    os.replace(path, new_path)
                    movie.path = new_path
                    movie.filename = new_name
                    self.session.add(movie)
                except OSError as e:
                    results["errors"] += 1
                    results["details"].append({"id": movie.id, "path": _safe_text(path), "error": _safe_text(str(e))})

            self.session.commit()
            return Response(content=json.dumps(results, ensure_ascii=True), media_type="application/json")
        except Exception as e:
            error_payload = {"ok": False, "error": _safe_text(str(e))}
            return Response(
                content=json.dumps(error_payload, ensure_ascii=True),
                media_type="application/json",
                status_code=500,
            )

    # -- Settings -------------------------------------------------------

    @staticmethod
    def get_app_config(session: Session) -> AppConfig:
        config = session.get(AppConfig, 1)
        if config:
            return config
        config = AppConfig(id=1)
        session.add(config)
        session.commit()
        return config
