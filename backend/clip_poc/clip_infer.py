from __future__ import annotations

import logging
from typing import Dict, List, Optional, Tuple

from PIL import Image

_MODEL_CACHE: Dict[Tuple[str, str], Tuple[object, object]] = {}
_LOGGED_MODEL_DEVICES: set[Tuple[str, str]] = set()
logger = logging.getLogger("moviegentleman.clip")


def _lazy_import_clip():
    try:
        import torch  # type: ignore
        import inspect  # type: ignore
        from transformers import CLIPModel, CLIPProcessor  # type: ignore
    except Exception as e:  # ImportError or runtime errors
        raise RuntimeError(
            "CLIP dependencies are not installed. "
            "Run: pip install -r backend/clip_poc/requirements.txt"
        ) from e
    return torch, inspect, CLIPModel, CLIPProcessor


def _resolve_device(device: Optional[str]) -> str:
    torch, _, _, _ = _lazy_import_clip()
    if device:
        return device
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def _get_model_processor(model_name: str, device: str):
    key = (model_name, device)
    if key in _MODEL_CACHE:
        return _MODEL_CACHE[key]
    torch, inspect, CLIPModel, CLIPProcessor = _lazy_import_clip()
    processor_kwargs = {}
    try:
        if "use_fast" in inspect.signature(CLIPProcessor.from_pretrained).parameters:
            processor_kwargs["use_fast"] = True
    except Exception:
        processor_kwargs = {}
    processor = CLIPProcessor.from_pretrained(model_name, **processor_kwargs)
    try:
        model = CLIPModel.from_pretrained(model_name).to(device)
        model.eval()
        _MODEL_CACHE[key] = (model, processor)
        if (model_name, device) not in _LOGGED_MODEL_DEVICES:
            _LOGGED_MODEL_DEVICES.add((model_name, device))
            try:
                actual = str(next(model.parameters()).device)
            except Exception:
                actual = device
            logger.info("event=clip.loaded model=%s device=%s", model_name, actual)
        return model, processor
    except RuntimeError as e:
        # If CUDA is available but incompatible with the GPU/driver, fall back to CPU.
        msg = str(e).lower()
        if device.startswith("cuda") and ("no kernel image" in msg or "cuda error" in msg):
            cpu_key = (model_name, "cpu")
            if cpu_key in _MODEL_CACHE:
                return _MODEL_CACHE[cpu_key]
            model = CLIPModel.from_pretrained(model_name).to("cpu")
            model.eval()
            _MODEL_CACHE[cpu_key] = (model, processor)
            if (model_name, "cpu") not in _LOGGED_MODEL_DEVICES:
                _LOGGED_MODEL_DEVICES.add((model_name, "cpu"))
                logger.warning("event=clip.fallback_to_cpu model=%s reason=cuda_incompatible", model_name)
            return model, processor
        raise


def get_image_label_probs(
    images: List[Image.Image],
    labels: List[str],
    prompt_template: str = "a photo of {}",
    device: Optional[str] = None,
    model_name: str = "openai/clip-vit-large-patch14",
    batch_size: int = 8,
) -> List[List[float]]:
    """
    Return per-image probabilities over labels.
    Shape: (num_images, num_labels).
    """
    if not images or not labels:
        return []
    torch, _, _, _ = _lazy_import_clip()
    resolved_device = _resolve_device(device)
    try:
        model, processor = _get_model_processor(model_name, resolved_device)
    except RuntimeError as e:
        msg = str(e).lower()
        if resolved_device.startswith("cuda") and ("no kernel image" in msg or "cuda error" in msg):
            resolved_device = "cpu"
            model, processor = _get_model_processor(model_name, resolved_device)
        else:
            raise

    try:
        resolved_device = str(next(model.parameters()).device)
    except Exception:
        pass

    texts = [prompt_template.format(lbl) for lbl in labels]
    text_inputs = processor(text=texts, padding=True, return_tensors="pt").to(resolved_device)

    probs_all: List[List[float]] = []

    for i in range(0, len(images), batch_size):
        batch_images = images[i : i + batch_size]
        image_inputs = processor(images=batch_images, return_tensors="pt").to(resolved_device)
        try:
            with torch.no_grad():
                outputs = model(**image_inputs, **text_inputs)
                logits_per_image = outputs.logits_per_image
                probs = logits_per_image.softmax(dim=1).cpu().tolist()
        except RuntimeError as e:
            msg = str(e).lower()
            if resolved_device.startswith("cuda") and ("no kernel image" in msg or "cuda error" in msg):
                # Retry this batch on CPU.
                resolved_device = "cpu"
                model, processor = _get_model_processor(model_name, resolved_device)
                text_inputs = processor(text=texts, padding=True, return_tensors="pt").to(resolved_device)
                image_inputs = processor(images=batch_images, return_tensors="pt").to(resolved_device)
                with torch.no_grad():
                    outputs = model(**image_inputs, **text_inputs)
                    logits_per_image = outputs.logits_per_image
                    probs = logits_per_image.softmax(dim=1).cpu().tolist()
            else:
                raise
        probs_all.extend(probs)

    return probs_all


def get_image_embedding(
    images: List[Image.Image],
    device: Optional[str] = None,
    model_name: str = "openai/clip-vit-large-patch14",
    batch_size: int = 8,
) -> List[float]:
    """
    Return a single normalized embedding vector (float list) for a set of images.
    Embedding is computed by averaging per-image CLIP image features.
    """
    if not images:
        return []

    torch, _, _, _ = _lazy_import_clip()
    resolved_device = _resolve_device(device)
    model, processor = _get_model_processor(model_name, resolved_device)

    try:
        resolved_device = str(next(model.parameters()).device)
    except Exception:
        pass

    feats_all = []
    for i in range(0, len(images), batch_size):
        batch_images = images[i : i + batch_size]
        image_inputs = processor(images=batch_images, return_tensors="pt").to(resolved_device)
        with torch.no_grad():
            feats = model.get_image_features(**image_inputs)
            feats = feats.float()
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-12)
            feats_all.append(feats)

    if not feats_all:
        return []
    feats = torch.cat(feats_all, dim=0)
    vec = feats.mean(dim=0)
    vec = vec / vec.norm().clamp(min=1e-12)
    return vec.detach().cpu().float().tolist()


def classify_pil_images(
    images: List[Image.Image],
    labels: List[str],
    top_k: int = 5,
    threshold: float = 0.0,
    prompt_template: str = "a photo of {}",
    device: Optional[str] = None,
    model_name: str = "openai/clip-vit-large-patch14",
) -> List[List[Dict[str, float]]]:
    """
    Top-k predictions per image, filtered by optional threshold.
    """
    probs = get_image_label_probs(
        images=images,
        labels=labels,
        prompt_template=prompt_template,
        device=device,
        model_name=model_name,
    )
    results: List[List[Dict[str, float]]] = []
    for pvec in probs:
        ranked = sorted(enumerate(pvec), key=lambda x: x[1], reverse=True)
        preds: List[Dict[str, float]] = []
        for idx, score in ranked[: max(1, min(top_k, len(labels)))]:
            if score >= threshold:
                preds.append({"label": labels[idx], "score": float(score)})
        results.append(preds)
    return results
