"""Hard checks for the product-ad pipeline.

    python -m frameforge.checks render  <video.mp4>       # 1080x1920, >= 62 s, has audio
    python -m frameforge.checks publish <project_dir>     # the publish block
    python -m frameforge.checks captions <project_dir>    # caption words == on_screen_text.md

Each prints a JSON result and exits 1 when the check fails.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from frameforge import TARGET_HEIGHT, TARGET_SECONDS, TARGET_WIDTH


@dataclass
class CheckResult:
    ok: bool
    problems: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def probe(path: Path) -> dict[str, Any]:
    """Return duration, width, height and audio presence using ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe is not installed")
    out = subprocess.run(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    data = json.loads(out)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    # The picture is what must run 62 s: a long audio track must not hide a short video.
    duration = float((video or {}).get("duration") or data.get("format", {}).get("duration") or 0)
    info = {
        "duration_seconds": round(duration, 3),
        "width": int(video["width"]) if video else 0,
        "height": int(video["height"]) if video else 0,
        "has_audio": audio is not None,
    }
    if audio is not None:
        info["max_volume_db"] = max_volume_db(path)
    return info


SILENCE_DB = -50.0  # a track that never gets louder than this is silent


def max_volume_db(path: Path) -> Optional[float]:
    """Peak level of the first audio track in dBFS (ffmpeg volumedetect); None if unknown."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0", "-af", "volumedetect",
         "-f", "null", "-"],
        capture_output=True, text=True,
    )
    match = re.search(r"max_volume:\s*(-?inf|-?[0-9.]+) dB", proc.stderr)
    if not match:
        return None
    value = match.group(1)
    return float("-inf") if "inf" in value else float(value)


def check_render(
    path: Path,
    *,
    min_seconds: float = TARGET_SECONDS,
    width: int = TARGET_WIDTH,
    height: int = TARGET_HEIGHT,
    require_audio: bool = True,
    probe_fn=probe,
) -> CheckResult:
    if not path.is_file():
        return CheckResult(False, [f"render not found: {path}"])
    try:
        info = probe_fn(path)
    except (RuntimeError, subprocess.CalledProcessError, ValueError, KeyError) as exc:
        return CheckResult(False, [f"could not probe {path}: {exc}"])
    problems = []
    if info["duration_seconds"] < min_seconds:
        problems.append(
            f"too short: {info['duration_seconds']:.3f} s, needs at least {min_seconds:.1f} s"
        )
    if (info["width"], info["height"]) != (width, height):
        problems.append(f"wrong size: {info['width']}x{info['height']}, needs {width}x{height}")
    if require_audio and not info["has_audio"]:
        problems.append("no audio track")
    elif require_audio and info.get("max_volume_db") is not None and info["max_volume_db"] < SILENCE_DB:
        problems.append(f"audio is silent (peak {info['max_volume_db']} dB)")
    return CheckResult(not problems, problems, info)


class CheckpointUnreadable(ValueError):
    pass


def _read_checkpoint_artifacts(project_dir: Path, stage: str) -> dict[str, Any]:
    """A stage's artifacts; {} if it has no checkpoint. Raises CheckpointUnreadable if it is broken."""
    path = project_dir / f"checkpoint_{stage}.json"
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        raise CheckpointUnreadable(f"checkpoint_{stage}.json cannot be read: {exc}") from None
    artifacts = data.get("artifacts") if isinstance(data, dict) else None
    if artifacts is None:
        return {}
    if not isinstance(artifacts, dict):
        raise CheckpointUnreadable(f"checkpoint_{stage}.json artifacts is not an object")
    return artifacts


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def on_screen_lines(project_dir: Path) -> list[str]:
    path = project_dir / "on_screen_text.md"
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def check_captions(project_dir: Path) -> CheckResult:
    """Every caption page (split at pageBreakAfter) must equal a typed line."""
    lines = on_screen_lines(project_dir)
    if not lines:
        return CheckResult(False, ["on_screen_text.md is missing or empty"])
    try:
        edit = _dict(_read_checkpoint_artifacts(project_dir, "edit").get("edit_decisions"))
    except CheckpointUnreadable as exc:
        return CheckResult(False, [str(exc)])
    words = _dict(_dict(edit.get("metadata")).get("captions")).get("words") or []
    if not isinstance(words, list) or not words:
        return CheckResult(False, ["edit_decisions.metadata.captions.words is empty"])

    shown: list[str] = []
    current: list[str] = []
    for w in words:
        w = _dict(w)
        current.append(str(w.get("word", "")))
        if w.get("pageBreakAfter"):
            shown.append(" ".join(current))
            current = []
    if current:
        shown.append(" ".join(current))

    allowed = set(lines)
    problems = [f"caption line not in on_screen_text.md: {text!r}" for text in shown if text not in allowed]
    # Compare by count, so a line typed twice must be shown twice.
    missing = sorted({line for line in lines if shown.count(line) < lines.count(line)})
    problems += [f"typed line not shown as often as it was typed: {line!r}" for line in missing]
    extra = sorted({text for text in shown if text in allowed and shown.count(text) > lines.count(text)})
    problems += [f"typed line shown more often than it was typed: {text!r}" for text in extra]
    info = {"caption_lines": shown, "unused_typed_lines": missing}
    return CheckResult(not problems, problems, info)


def check_publish(project_dir: Path, *, probe_fn=probe) -> CheckResult:
    """The publish block: final render length/size plus the product-match verdicts."""
    problems: list[str] = []
    try:
        compose = _dict(_read_checkpoint_artifacts(project_dir, "compose").get("render_report"))
        assets = _dict(_read_checkpoint_artifacts(project_dir, "assets").get("asset_manifest"))
    except CheckpointUnreadable as exc:
        return CheckResult(False, [str(exc)])
    outputs = compose.get("outputs") or []
    first = _dict(outputs[0]) if isinstance(outputs, list) and outputs else {}
    if not isinstance(first.get("path"), str) or not first["path"]:
        return CheckResult(False, ["no render_report outputs; compose has not finished"])
    base = project_dir.resolve()
    raw = Path(first["path"])
    render_path = (raw if raw.is_absolute() else base / raw).resolve()
    if base not in render_path.parents:
        # The final render must be this project's own file, not any video on disk.
        return CheckResult(False, [f"render is outside the project folder: {first['path']}"])
    render = check_render(render_path, probe_fn=probe_fn)
    problems.extend(render.problems)

    final_review = _dict(_read_checkpoint_artifacts(project_dir, "compose").get("final_review"))
    if final_review.get("status") != "pass":
        problems.append(f"final_review status is {final_review.get('status')!r}, needs 'pass'")
    reviewed = final_review.get("output_path")
    reviewed_path = None
    if isinstance(reviewed, str) and reviewed:
        raw_reviewed = Path(reviewed)
        reviewed_path = (raw_reviewed if raw_reviewed.is_absolute() else base / raw_reviewed).resolve()
    if reviewed_path != render_path:
        # A passing review of some other file says nothing about this render.
        problems.append(f"final_review.output_path {reviewed!r} is not the render {first['path']!r}")

    match = _dict(_dict(assets.get("metadata")).get("product_match"))
    if not match:
        problems.append("asset_manifest.metadata.product_match is missing")
    # Only a real JSON true counts: "false", 1 or "yes" do not unlock publishing.
    bad = sorted(str(k) for k, v in match.items() if not (isinstance(v, dict) and v.get("matches_photo") is True))
    if bad:
        problems.append("clips that do not match their photo: " + ", ".join(bad))
    asset_list = assets.get("assets", [])
    if not isinstance(asset_list, list):
        problems.append("asset_manifest.assets is not a list")
        asset_list = []
    clip_ids = sorted(
        str(a["id"]) for a in map(_dict, asset_list) if a.get("type") == "video" and a.get("id")
    )
    unchecked = [c for c in clip_ids if c not in match]
    if unchecked:
        problems.append("clips with no product-match verdict: " + ", ".join(unchecked))

    captions = check_captions(project_dir)
    problems.extend(captions.problems)

    info = {"render": render.info, "render_path": str(render_path), "captions": captions.info}
    return CheckResult(not problems, problems, info)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FrameForge product-ad checks")
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render")
    r.add_argument("path", type=Path)
    r.add_argument("--min-seconds", type=float, default=TARGET_SECONDS)
    p = sub.add_parser("publish")
    p.add_argument("project_dir", type=Path)
    c = sub.add_parser("captions")
    c.add_argument("project_dir", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "render":
        result = check_render(args.path, min_seconds=args.min_seconds)
    elif args.cmd == "publish":
        result = check_publish(args.project_dir)
    else:
        result = check_captions(args.project_dir)
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
