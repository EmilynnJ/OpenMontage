"""Hard checks for the product-ad pipeline.

    python -m frameforge.checks render  <video.mp4>       # 1080x1920, >= 62 s, has audio
    python -m frameforge.checks publish <project_dir>     # the publish block
    python -m frameforge.checks captions <project_dir>    # caption words == on_screen_text.md

Each prints a JSON result and exits 1 when the check fails.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from frameforge import TARGET_HEIGHT, TARGET_SECONDS, TARGET_WIDTH

DURATION_TOLERANCE = 0.05  # ffprobe rounding; 61.95 s counts as 62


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
    duration = float(data.get("format", {}).get("duration") or (video or {}).get("duration") or 0)
    return {
        "duration_seconds": round(duration, 3),
        "width": int(video["width"]) if video else 0,
        "height": int(video["height"]) if video else 0,
        "has_audio": audio is not None,
    }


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
    if info["duration_seconds"] + DURATION_TOLERANCE < min_seconds:
        problems.append(
            f"too short: {info['duration_seconds']:.2f} s, needs at least {min_seconds:.0f} s"
        )
    if (info["width"], info["height"]) != (width, height):
        problems.append(f"wrong size: {info['width']}x{info['height']}, needs {width}x{height}")
    if require_audio and not info["has_audio"]:
        problems.append("no audio track")
    return CheckResult(not problems, problems, info)


def _read_checkpoint_artifacts(project_dir: Path, stage: str) -> dict[str, Any]:
    path = project_dir / f"checkpoint_{stage}.json"
    if not path.is_file():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f).get("artifacts", {}) or {}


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
    edit = _read_checkpoint_artifacts(project_dir, "edit").get("edit_decisions", {})
    words = ((edit.get("metadata") or {}).get("captions") or {}).get("words") or []
    if not words:
        return CheckResult(False, ["edit_decisions.metadata.captions.words is empty"])

    shown: list[str] = []
    current: list[str] = []
    for w in words:
        current.append(str(w.get("word", "")))
        if w.get("pageBreakAfter"):
            shown.append(" ".join(current))
            current = []
    if current:
        shown.append(" ".join(current))

    allowed = set(lines)
    problems = [f"caption line not in on_screen_text.md: {text!r}" for text in shown if text not in allowed]
    missing = [line for line in lines if line not in shown]
    problems += [f"typed line never shown as a caption: {line!r}" for line in missing]
    info = {"caption_lines": shown, "unused_typed_lines": missing}
    return CheckResult(not problems, problems, info)


def check_publish(project_dir: Path, *, probe_fn=probe) -> CheckResult:
    """The publish block: final render length/size plus the product-match verdicts."""
    problems: list[str] = []
    compose = _read_checkpoint_artifacts(project_dir, "compose").get("render_report", {})
    outputs = compose.get("outputs") or []
    if not outputs:
        return CheckResult(False, ["no render_report outputs; compose has not finished"])
    render_path = Path(outputs[0]["path"])
    if not render_path.is_absolute():
        candidate = project_dir / render_path
        render_path = candidate if candidate.exists() else Path.cwd() / render_path
    render = check_render(render_path, probe_fn=probe_fn)
    problems.extend(render.problems)

    assets = _read_checkpoint_artifacts(project_dir, "assets").get("asset_manifest", {})
    match = (assets.get("metadata") or {}).get("product_match") or {}
    if not match:
        problems.append("asset_manifest.metadata.product_match is missing")
    bad = sorted(k for k, v in match.items() if not (isinstance(v, dict) and v.get("matches_photo")))
    if bad:
        problems.append("clips that do not match their photo: " + ", ".join(bad))
    clip_ids = sorted(a["id"] for a in assets.get("assets") or [] if a.get("type") == "video" and a.get("id"))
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
