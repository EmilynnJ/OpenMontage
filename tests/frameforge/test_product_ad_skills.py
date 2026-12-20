from pathlib import Path

from tools.video.video_compose import VideoCompose

SKILLS = Path(__file__).resolve().parents[2] / "skills" / "pipelines" / "product-ad"


def test_the_locked_renderer_family_routes_to_the_caption_renderer():
    text = (SKILLS / "proposal-director.md").read_text(encoding="utf-8")
    assert "renderer_family: cinematic-trailer" in text
    assert VideoCompose.RENDERER_FAMILY_MAP["cinematic-trailer"] == "CinematicRenderer"
    compose = (SKILLS / "compose-director.md").read_text(encoding="utf-8")
    assert '"captions": edit_decisions["metadata"]["captions"]' in compose
