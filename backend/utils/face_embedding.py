from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class FaceSample:
    embedding: np.ndarray  # shape [dim], float32, normalized
    score: float
    area: float


_FACE_APP_CACHE: dict[str, object] = {}


def _lazy_import_insightface():
    try:
        from insightface.app import FaceAnalysis  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "Face embedding dependencies are not installed. "
            "Run: pip install insightface onnxruntime-gpu opencv-python"
        ) from e
    return FaceAnalysis


def _get_face_app(model_name: str = "buffalo_l"):
    """
    Create (and cache) an InsightFace FaceAnalysis app.
    """
    key = model_name
    if key in _FACE_APP_CACHE:
        return _FACE_APP_CACHE[key]

    FaceAnalysis = _lazy_import_insightface()
    # Prefer GPU if available; onnxruntime will pick provider based on install.
    app = FaceAnalysis(name=model_name, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
    app.prepare(ctx_id=0, det_size=(640, 640))
    _FACE_APP_CACHE[key] = app
    return app


def _pil_to_bgr_np(image: Image.Image) -> np.ndarray:
    rgb = np.asarray(image.convert("RGB"))
    return rgb[:, :, ::-1].copy()


def _normalize(v: np.ndarray) -> np.ndarray:
    v = v.astype(np.float32, copy=False)
    n = float(np.linalg.norm(v))
    if n <= 1e-12:
        return v
    return (v / n).astype(np.float32, copy=False)


def extract_face_embeddings_from_images(
    images: List[Image.Image],
    model_name: str = "buffalo_l",
    min_det_score: float = 0.55,
    min_face_area: int = 64 * 64,
    max_faces_per_image: int = 1,
    require_female: bool = False,
) -> List[FaceSample]:
    """
    Detect faces in images and return normalized face embeddings.
    Picks up to `max_faces_per_image` faces per image, prioritizing larger faces.
    """
    if not images:
        return []

    app = _get_face_app(model_name=model_name)
    samples: List[FaceSample] = []

    for im in images:
        bgr = _pil_to_bgr_np(im)
        faces = app.get(bgr)
        if not faces:
            continue

        scored: List[Tuple[float, float, object]] = []
        for f in faces:
            try:
                det_score = float(getattr(f, "det_score", 0.0))

                if require_female:
                    # Best-effort: different InsightFace builds/models may expose `sex` or `gender`.
                    sex = getattr(f, "sex", None)
                    gender = getattr(f, "gender", None)
                    # Common patterns:
                    # - `sex` is "F"/"M"
                    # - `gender` is 0/1 (unknown mapping), so only accept an explicit female marker.
                    if isinstance(sex, str) and sex.upper() not in {"F", "FEMALE"}:
                        continue
                    if isinstance(sex, (int, float)) and int(sex) != 0:
                        # Treat 0 as female only when present (conservative).
                        continue
                    if isinstance(gender, str) and gender.upper() not in {"F", "FEMALE"}:
                        continue
                    if isinstance(gender, (int, float)) and int(gender) != 0:
                        continue

                bbox = getattr(f, "bbox", None)
                if bbox is None:
                    continue
                x1, y1, x2, y2 = [float(x) for x in bbox]
                area = max(0.0, x2 - x1) * max(0.0, y2 - y1)
                if det_score < min_det_score:
                    continue
                if area < float(min_face_area):
                    continue
                scored.append((area, det_score, f))
            except Exception:
                continue

        if not scored:
            continue
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        for area, det_score, f in scored[: max(1, max_faces_per_image)]:
            emb = getattr(f, "embedding", None)
            if emb is None:
                continue
            v = _normalize(np.asarray(emb, dtype=np.float32))
            samples.append(FaceSample(embedding=v, score=float(det_score), area=float(area)))

    return samples


def compute_centroid_from_samples(samples: List[FaceSample], target_faces: int = 20) -> Tuple[List[float], int]:
    """
    Compute a single normalized centroid embedding from already-extracted face samples.
    Returns (embedding_list, used_face_count).
    """
    if not samples:
        return [], 0

    samples = list(samples)
    samples.sort(key=lambda s: (s.area, s.score), reverse=True)
    picked = samples[: max(1, min(int(target_faces), len(samples)))]
    M = np.stack([s.embedding for s in picked], axis=0)
    centroid = _normalize(M.mean(axis=0))
    return centroid.astype(np.float32).tolist(), int(len(picked))


def compute_movie_face_embedding(
    images: List[Image.Image],
    model_name: str = "buffalo_l",
    target_faces: int = 20,
    max_faces_per_image: int = 1,
) -> Tuple[List[float], int]:
    """
    Compute a single normalized embedding for a movie from a list of sampled frames.
    Returns (embedding_list, used_face_count).
    """
    samples = extract_face_embeddings_from_images(
        images=images,
        model_name=model_name,
        max_faces_per_image=max_faces_per_image,
    )
    if not samples:
        return [], 0

    return compute_centroid_from_samples(samples=samples, target_faces=target_faces)
