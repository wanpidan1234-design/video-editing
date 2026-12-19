"""Rank pre-screened stills by visual variety. Requires Pillow and NumPy."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def features(path):
    with Image.open(path) as image:
        image.draft("RGB", (160, 90))
        gray = ImageOps.exif_transpose(image).convert("L").resize((64, 36), Image.Resampling.BILINEAR)
    pixels = np.asarray(gray, dtype=np.float32).ravel()
    pixels -= pixels.mean()
    norm = np.linalg.norm(pixels)
    if norm < 1:
        raise ValueError(f"Flat image, remove from candidates: {path}")
    return pixels / norm


def choose(vectors, count, similarity, preferred=0):
    """Keep preferred images first, then maximize distance to the nearest selection."""
    closest = np.full(len(vectors), -1.0, dtype=np.float32)
    selected = []
    for _ in range(min(count, len(vectors))):
        pending = np.flatnonzero(closest[:preferred] < similarity)
        index = int(pending[0]) if pending.size else int(closest.argmin())
        if closest[index] >= similarity:
            break
        selected.append(index)
        scores = np.einsum("ij,j->i", vectors, vectors[index])
        np.maximum(closest, scores, out=closest)
        closest[index] = 1
    return selected


def images(folder):
    if not folder.is_dir():
        raise ValueError(f"Missing directory: {folder}")
    return sorted(p.resolve() for p in folder.rglob("*")
                  if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".webp", ".png"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path, help="New JSON file containing selected paths")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--similarity", type=float, default=0.99,
                        help="Reject normalized thumbnail correlation at or above this value")
    parser.add_argument("--prefer", type=Path, help="Consider images in this folder first")
    args = parser.parse_args()
    if args.count < 1 or not 0 < args.similarity < 1:
        parser.error("Use a positive count and a similarity strictly between 0 and 1")
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}")
    preferred = images(args.prefer) if args.prefer else []
    paths = list(dict.fromkeys(preferred + images(args.folder)))
    if not paths:
        parser.error("No images found")
    with ThreadPoolExecutor(max_workers=4) as pool:
        vectors = np.stack(list(pool.map(features, paths)))
    selected = choose(vectors, args.count, args.similarity, len(preferred))
    result = {"candidates": len(paths), "requested": args.count, "similarity": args.similarity,
              "selected": [str(paths[i]) for i in selected]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(f"Kept {len(selected)}/{args.count} from {len(paths)} candidates: {args.output}")
    if len(selected) < args.count:
        raise SystemExit("Shortfall: add distinct sources and rerun with a new output")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
