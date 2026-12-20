"""Prepare the owner's product photos for photo-locked image-to-video.

Each photo in ``<project>/assets/images/product/originals/`` is scaled to fit
inside a 1080x1920 canvas (never cropped, never upscaled past 2x) and centered
on a clean solid background. The result is written to
``<project>/assets/images/product/<photo_id>.png`` and listed in
``photos.json`` with SHA-256 hashes of the original and the prepared file, so
reviewers can prove which photo every clip came from.

Usage::

    python -m frameforge.product_photos projects/<project_id> [--background "#0E0D0C"]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps

from frameforge import TARGET_HEIGHT, TARGET_WIDTH

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}  # what Pillow opens; no HEIC
DEFAULT_BACKGROUND = "#0E0D0C"
MAX_UPSCALE = 2.0


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _photo_id(path: Path) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")
    return slug or "photo"


def prepare_photo(
    src: Path,
    dst: Path,
    *,
    background: str = DEFAULT_BACKGROUND,
    width: int = TARGET_WIDTH,
    height: int = TARGET_HEIGHT,
) -> dict:
    """Fit ``src`` onto a ``width`` x ``height`` canvas and save it as PNG."""
    with Image.open(src) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGBA")
    scale = min(width / img.width, height / img.height, MAX_UPSCALE)
    new_size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    resized = img.resize(new_size, Image.LANCZOS)
    canvas = Image.new("RGBA", (width, height), background)
    offset = ((width - new_size[0]) // 2, (height - new_size[1]) // 2)
    canvas.alpha_composite(resized, offset)
    dst.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(dst, format="PNG")
    return {
        "scale": round(scale, 4),
        "placed_size": list(new_size),
        "offset": list(offset),
        "canvas": [width, height],
        "background": background,
    }


def prepare_project(project_dir: Path, *, background: str = DEFAULT_BACKGROUND) -> dict:
    """Prepare every original photo in a project and write ``photos.json``."""
    product_dir = project_dir / "assets" / "images" / "product"
    originals = product_dir / "originals"
    if not originals.is_dir():
        raise FileNotFoundError(
            f"No originals folder: {originals}. Put the product photos there first."
        )
    sources = sorted(
        (p for p in originals.iterdir() if p.is_file() and p.suffix.lower() in PHOTO_EXTENSIONS),
        key=lambda p: p.name.lower(),
    )
    if not sources:
        raise FileNotFoundError(f"No photos found in {originals}")

    photos = []
    used: set[str] = set()
    for src in sources:
        base = _photo_id(src)
        photo_id, n = base, 1
        while photo_id in used:  # e.g. a.jpg, a.png and a-2.jpg never share an id
            n += 1
            photo_id = f"{base}-{n}"
        used.add(photo_id)
        dst = product_dir / f"{photo_id}.png"
        placement = prepare_photo(src, dst, background=background)
        photos.append(
            {
                "photo_id": photo_id,
                "original": str(src.relative_to(project_dir)),
                "original_sha256": _sha256(src),
                "prepared": str(dst.relative_to(project_dir)),
                "prepared_sha256": _sha256(dst),
                **placement,
            }
        )

    manifest = {
        "version": "1.0",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "photos": photos,
    }
    with open(product_dir / "photos.json", "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--background", default=DEFAULT_BACKGROUND)
    args = parser.parse_args(argv)
    try:
        manifest = prepare_project(args.project_dir, background=args.background)
    except (FileNotFoundError, OSError, ValueError) as exc:
        # OSError covers unreadable or damaged images (PIL's UnidentifiedImageError
        # is one); ValueError covers a --background colour PIL cannot read.
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for photo in manifest["photos"]:
        print(f"{photo['photo_id']}: {photo['prepared']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
