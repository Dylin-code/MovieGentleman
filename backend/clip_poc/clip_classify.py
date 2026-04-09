#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
from typing import List, Tuple

from PIL import Image

from backend.clip_poc.clip_infer import classify_pil_images


def load_images(paths: List[Path]) -> Tuple[List[Image.Image], List[str]]:
    images = []
    names = []
    for p in paths:
        try:
            img = Image.open(p).convert("RGB")
            images.append(img)
            names.append(str(p))
        except Exception as e:
            print(f"Skip {p}: {e}")
    return images, names


def chunked(xs, n):
    for i in range(0, len(xs), n):
        yield xs[i : i + n]


def main():
    parser = argparse.ArgumentParser(
        description="Zero-shot image classification with CLIP (openai/clip-vit-large-patch14)."
    )
    parser.add_argument(
        "--image_dir",
        type=str,
        default=None,
        help="Directory containing images. If set, will scan common image extensions.",
    )
    parser.add_argument(
        "--images",
        type=str,
        nargs="*",
        default=None,
        help="Explicit image paths (overrides --image_dir).",
    )
    parser.add_argument(
        "--labels",
        type=str,
        nargs="+",
        required=True,
        help="Fixed label list to classify into.",
    )
    parser.add_argument(
        "--prompt_template",
        type=str,
        default="a photo of {}",
        help="Text prompt template for labels.",
    )
    parser.add_argument(
        "--top_k",
        type=int,
        default=3,
        help="Return top-k labels per image.",
    )
    parser.add_argument(
        "--batch_size",
        type=int,
        default=8,
        help="Image batch size for inference.",
    )
    parser.add_argument(
        "--device",
        type=str,
        default=None,
        help='Device override, e.g. "cpu", "cuda", "mps". Default: auto.',
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help="Optional path to save JSON results.",
    )
    args = parser.parse_args()

    # Resolve image paths
    if args.images:
        image_paths = [Path(p) for p in args.images]
    elif args.image_dir:
        exts = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
        image_paths = [
            p
            for p in Path(args.image_dir).rglob("*")
            if p.suffix.lower() in exts
        ]
    else:
        raise SystemExit("Provide --images or --image_dir.")

    if not image_paths:
        raise SystemExit("No images found.")

    results = []

    for batch_paths in chunked(image_paths, args.batch_size):
        batch_images, batch_names = load_images(batch_paths)
        if not batch_images:
            continue

        preds_per_image = classify_pil_images(
            images=batch_images,
            labels=args.labels,
            top_k=args.top_k,
            prompt_template=args.prompt_template,
            device=args.device,
            threshold=0.0,
        )

        for name, preds in zip(batch_names, preds_per_image):
            results.append({"image": name, "predictions": preds})

    # Print readable output
    for r in results:
        pred_str = ", ".join(
            f"{p['label']} ({p['score']:.3f})" for p in r["predictions"]
        )
        print(f"{r['image']}: {pred_str}")

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
