import json
from pathlib import Path

from PIL import Image

from frameforge.contact_sheet import build_project
from tests.frameforge.conftest import make_photo, make_video


def test_each_clip_is_shown_beside_its_source_photo(tmp_path):
    project = tmp_path / "p"
    make_photo(project / "assets/images/product/vial.png", size=(1080, 1920))
    make_video(project / "assets/video/s01.mp4", 3, audio=False)
    (project / "checkpoint_scene_plan.json").write_text(json.dumps({"artifacts": {"scene_plan": {
        "metadata": {"shots": [{"scene_id": "s01", "source_photo": "assets/images/product/vial.png"}]}}}}))

    index = build_project(project)

    assert index["problems"] == []
    [entry] = index["sheets"]
    assert entry["layout"] == ["source_photo", "clip_first", "clip_middle", "clip_last"]
    assert entry["question"] == "Does the product in this clip match its photo?"
    with Image.open(project / entry["sheet"]) as sheet:
        assert sheet.height == 640 + 32
        assert sheet.width > 4 * 300  # four panels side by side
        sheet = sheet.convert("RGB")
        # panel 1 is the photo (dark gray), panels 2-4 are clip frames (mid gray)
        photo_px = sheet.getpixel((16 + 20, 16 + 320))
        assert all(abs(c - 60) < 12 for c in photo_px)
        panel_w = (640 * 1080) // 1920
        for i in (1, 2, 3):
            px = sheet.getpixel((16 + i * (panel_w + 16) + panel_w // 2, 16 + 320))
            assert all(abs(c - 128) < 20 for c in px), (i, px)
    assert len(entry["clip_sha256"]) == 64 and len(entry["source_photo_sha256"]) == 64
    assert entry["clip"] == "assets/video/s01.mp4" and not entry["source_photo"].startswith("/")
    assert json.loads((project / "artifacts/asset_review/index.json").read_text())["sheets"][0]["asset_id"] == "s01"


def test_a_missing_photo_is_reported_not_skipped_silently(tmp_path):
    project = tmp_path / "p"
    make_video(project / "assets/video/s01.mp4", 2, audio=False)
    (project / "checkpoint_scene_plan.json").write_text(json.dumps({"artifacts": {"scene_plan": {
        "metadata": {"shots": [{"scene_id": "s01", "source_photo": "assets/images/product/gone.png"}]}}}}))
    index = build_project(project)
    assert index["sheets"] == [] and "source photo not found" in index["problems"][0]


def test_an_asset_id_that_is_a_path_is_refused(tmp_path):
    project = tmp_path / "p"
    make_photo(project / "assets/images/product/vial.png", size=(1080, 1920))
    make_video(project / "assets/video/s01.mp4", 2, audio=False)
    (project / "checkpoint_assets.json").write_text(json.dumps({"artifacts": {"asset_manifest": {"assets": [
        {"id": "../../product_sheet", "type": "video", "path": "assets/video/s01.mp4"}],
        "metadata": {"source_photos": {"../../product_sheet": "assets/images/product/vial.png"}}}}}))
    index = build_project(project)
    assert index["sheets"] == [] and "invalid asset id" in index["problems"][0]
    assert not (project / "product_sheet.png").exists()


def test_a_clip_that_fails_this_time_keeps_no_old_sheet(tmp_path):
    project = tmp_path / "p"
    make_video(project / "assets/video/s01.mp4", 2, audio=False)
    stale = project / "artifacts/asset_review/s01.png"
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"last run's sheet")
    (project / "checkpoint_scene_plan.json").write_text(json.dumps({"artifacts": {"scene_plan": {
        "metadata": {"shots": [{"scene_id": "s01", "source_photo": "assets/images/product/gone.png"}]}}}}))
    index = build_project(project)
    assert index["sheets"] == [] and not stale.exists()


def test_clips_found_by_scene_id_work_from_a_relative_project_path(tmp_path, monkeypatch):
    # The documented CLI passes projects/<id>, a relative path, before any assets checkpoint exists.
    monkeypatch.chdir(tmp_path)
    project = tmp_path / "projects" / "ad"
    make_photo(project / "assets/images/product/vial.png", size=(1080, 1920))
    make_video(project / "assets/video/s01.mp4", 2, audio=False)
    (project / "checkpoint_scene_plan.json").write_text(json.dumps({"artifacts": {"scene_plan": {
        "metadata": {"shots": [{"scene_id": "s01", "source_photo": "assets/images/product/vial.png"}]}}}}))
    index = build_project(Path("projects/ad"))
    assert index["problems"] == [] and index["sheets"][0]["clip"] == "assets/video/s01.mp4"


def test_a_folder_where_an_old_sheet_was_does_not_stop_the_review(tmp_path):
    project = tmp_path / "p"
    make_video(project / "assets/video/s01.mp4", 2, audio=False)
    (project / "artifacts/asset_review/s01.png").mkdir(parents=True)
    (project / "checkpoint_scene_plan.json").write_text(json.dumps({"artifacts": {"scene_plan": {
        "metadata": {"shots": [{"scene_id": "s01", "source_photo": "assets/images/product/gone.png"}]}}}}))
    index = build_project(project)
    assert index["sheets"] == [] and "source photo not found" in index["problems"][0]
