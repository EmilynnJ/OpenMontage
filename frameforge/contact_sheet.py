"""Clip-beside-photo review sheets for the product-ad asset gate.

For each video asset in the project's assets checkpoint (or, before that is
written, each ``assets/video/*.mp4`` named after a scene id), this writes
``artifacts/asset_review/<asset_id>.png``: the source photo on the left, then
the first, middle and last frame of the clip, all at the same height, with
nothing drawn on top. ``artifacts/asset_review/index.json`` lists every sheet
with its clip, photo and hashes so a web app can show them side by side.

Usage::

    python -m frameforge.contact_sheet projects/<project_id>
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

from PIL import Image

from frameforge.checks import probe

PANEL_HEIGHT = 640
GAP = 16
BACKGROUND = (14, 13, 12)


SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _shots_by_scene(project_dir: Path) -> dict[str, dict[str, Any]]:
    scene_plan = _load_json(project_dir / "checkpoint_scene_plan.json").get("artifacts", {}).get("scene_plan", {})
    shots = (scene_plan.get("metadata") or {}).get("shots") or []
    return {s["scene_id"]: s for s in shots if isinstance(s, dict) and s.get("scene_id")}


def _clips(project_dir: Path) -> list[dict[str, Any]]:
    """Clips from the assets checkpoint, else from assets/video/<scene_id>.mp4."""
    manifest = _load_json(project_dir / "checkpoint_assets.json").get("artifacts", {}).get("asset_manifest", {})
    source_photos = (manifest.get("metadata") or {}).get("source_photos") or {}
    shots = _shots_by_scene(project_dir)
    clips = []
    for asset in manifest.get("assets") or []:
        if asset.get("type") != "video":
            continue
        photo = source_photos.get(asset["id"])
        if isinstance(photo, dict):
            photo = photo.get("path") or photo.get("prepared")
        if not photo and asset.get("scene_id") in shots:
            photo = shots[asset["scene_id"]].get("source_photo")
        clips.append({"asset_id": asset["id"], "scene_id": asset.get("scene_id"), "clip": asset["path"], "photo": photo})
    if clips:
        return clips
    for scene_id, shot in sorted(shots.items()):
        clip = project_dir / "assets" / "video" / f"{scene_id}.mp4"
        if clip.exists():
            # Store it relative to the project, like manifest paths, so _resolve
            # never prefixes the project folder a second time.
            clips.append({"asset_id": scene_id, "scene_id": scene_id,
                          "clip": f"assets/video/{scene_id}.mp4", "photo": shot.get("source_photo")})
    return clips


def _resolve(project_dir: Path, value: Any) -> Path | None:
    """A path inside the project, or None. Never falls back to the working directory."""
    if not isinstance(value, str) or not value:
        return None
    base = project_dir.resolve()
    p = Path(value)
    resolved = (p if p.is_absolute() else base / p).resolve()
    return resolved if base in resolved.parents else None


def _remove_stale(path: Path) -> None:
    """Drop last run's sheet. Only a file or link is removed; nothing here may stop the run."""
    if path.is_symlink() or path.is_file():
        with contextlib.suppress(OSError):
            path.unlink()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_frame(clip: Path, seconds: Optional[float], out: Path) -> None:
    """Save one frame. ``seconds=None`` means the clip's very last frame."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not installed")
    if seconds is None:
        # Seeking to "duration - epsilon" often lands past the last frame;
        # decode the final second and keep overwriting until the end instead.
        cmd = [ffmpeg, "-v", "error", "-y", "-sseof", "-1", "-i", str(clip), "-update", "1", str(out)]
    else:
        cmd = [ffmpeg, "-v", "error", "-y", "-ss", f"{max(seconds, 0):.3f}", "-i", str(clip), "-frames:v", "1", str(out)]
    subprocess.run(cmd, check=True)
    if not out.exists():
        raise RuntimeError(f"could not read a frame from {clip}")


def _fit_height(img: Image.Image, height: int) -> Image.Image:
    scale = height / img.height
    return img.convert("RGB").resize((max(1, round(img.width * scale)), height), Image.LANCZOS)


def build_sheet(photo: Path, clip: Path, out: Path) -> dict[str, Any]:
    duration = probe(clip)["duration_seconds"]
    times: list[Optional[float]] = [0.0, duration / 2, None]
    panels = []
    with tempfile.TemporaryDirectory() as tmp:
        with Image.open(photo) as src:
            panels.append(_fit_height(src, PANEL_HEIGHT))
        for i, t in enumerate(times):
            frame = Path(tmp) / f"f{i}.png"
            _extract_frame(clip, t, frame)
            with Image.open(frame) as f:
                panels.append(_fit_height(f, PANEL_HEIGHT))
    width = sum(p.width for p in panels) + GAP * (len(panels) + 1)
    sheet = Image.new("RGB", (width, PANEL_HEIGHT + 2 * GAP), BACKGROUND)
    x = GAP
    for panel in panels:
        sheet.paste(panel, (x, GAP))
        x += panel.width + GAP
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return {"frame_times_seconds": [0.0, round(duration / 2, 3), "last"], "clip_duration_seconds": duration}


def build_project(project_dir: Path) -> dict[str, Any]:
    review_dir = project_dir / "artifacts" / "asset_review"
    entries, problems = [], []
    for clip in _clips(project_dir):
        asset_id = str(clip["asset_id"] or "")
        if not SAFE_ID.match(asset_id):
            # The id becomes a file name: never let it climb out of asset_review/.
            problems.append(f"{asset_id!r}: invalid asset id")
            continue
        photo = _resolve(project_dir, clip["photo"])
        clip_path = _resolve(project_dir, clip["clip"])
        _remove_stale(review_dir / f"{asset_id}.png")  # a skipped clip keeps no old sheet
        if not photo or not photo.exists():
            problems.append(f"{asset_id}: source photo not found in the project ({clip['photo']})")
            continue
        if not clip_path or not clip_path.exists():
            problems.append(f"{asset_id}: clip not found in the project ({clip['clip']})")
            continue
        sheet = review_dir / f"{asset_id}.png"
        try:
            details = build_sheet(photo, clip_path, sheet)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
            # One broken clip must not stop the review of the others.
            problems.append(f"{asset_id}: could not build the sheet ({exc})")
            _remove_stale(sheet)  # never serve last run's sheet for this clip
            continue
        base = project_dir.resolve()
        entries.append(
            {
                "asset_id": asset_id,
                "scene_id": clip["scene_id"],
                "clip": clip_path.relative_to(base).as_posix(),
                "clip_sha256": _sha256(clip_path),
                "source_photo": photo.relative_to(base).as_posix(),
                "source_photo_sha256": _sha256(photo),
                "sheet": str(sheet.relative_to(project_dir)),
                "layout": ["source_photo", "clip_first", "clip_middle", "clip_last"],
                "question": "Does the product in this clip match its photo?",
                **details,
            }
        )
    index = {"version": "1.0", "sheets": entries, "problems": problems}
    review_dir.mkdir(parents=True, exist_ok=True)
    with open(review_dir / "index.json", "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project_dir", type=Path)
    args = parser.parse_args(argv)
    index = build_project(args.project_dir)
    for entry in index["sheets"]:
        print(f"{entry['asset_id']}: {entry['sheet']}")
    for problem in index["problems"]:
        print(f"problem: {problem}", file=sys.stderr)
    if not index["sheets"]:
        print("error: no clips found to review", file=sys.stderr)
        return 1
    return 1 if index["problems"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
