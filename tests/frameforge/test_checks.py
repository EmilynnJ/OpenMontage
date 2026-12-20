import json
from pathlib import Path

from frameforge.checks import check_captions, check_publish, check_render
from tests.frameforge.conftest import make_video


def _probe(duration, w=1080, h=1920, audio=True):
    return lambda _path: {"duration_seconds": duration, "width": w, "height": h, "has_audio": audio}


def test_render_must_be_62_seconds_vertical_with_audio(tmp_path):
    f = tmp_path / "x.mp4"
    f.write_bytes(b"0")
    assert check_render(f, probe_fn=_probe(62.0)).ok
    assert not check_render(f, probe_fn=_probe(61.97)).ok  # 62 s means 62 s
    short = check_render(f, probe_fn=_probe(58.0))
    assert not short.ok and "too short" in short.problems[0]
    assert not check_render(f, probe_fn=_probe(62.0, 1920, 1080)).ok
    assert not check_render(f, probe_fn=_probe(62.0, audio=False)).ok
    assert not check_render(tmp_path / "missing.mp4", probe_fn=_probe(62.0)).ok


def test_real_ffprobe_on_short_and_full_renders(tmp_path):
    full = make_video(tmp_path / "full.mp4", 62)
    short = make_video(tmp_path / "short.mp4", 20)
    silent = make_video(tmp_path / "silent.mp4", 62, silent=True)
    assert check_render(full).ok
    assert not check_render(short).ok
    quiet = check_render(silent)
    assert not quiet.ok and "silent" in quiet.problems[0]


def _write_cp(project: Path, stage: str, artifacts: dict) -> None:
    project.mkdir(parents=True, exist_ok=True)
    (project / f"checkpoint_{stage}.json").write_text(json.dumps({"stage": stage, "artifacts": artifacts}))


def _words(*lines):
    out = []
    for line in lines:
        tokens = line.split(" ")
        for i, t in enumerate(tokens):
            out.append({"word": t, "startMs": 0, "endMs": 1, "pageBreakAfter": i == len(tokens) - 1})
    return out


def test_captions_must_be_the_owners_exact_words(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\nSealed with intention\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio", "Sealed with intention")}}}})
    assert check_captions(project).ok

    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio", "Sealed with intension")}}}})
    result = check_captions(project)
    assert not result.ok and "intension" in result.problems[0]


def test_publish_is_blocked_by_short_render_or_mismatched_clip(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    render = project / "renders" / "final.mp4"
    render.parent.mkdir()
    render.write_bytes(b"0")
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": {"status": "pass", "output_path": "renders/final.mp4"}})
    _write_cp(project, "assets", {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": True}}}}})

    assert check_publish(project, probe_fn=_probe(62.4)).ok
    short = check_publish(project, probe_fn=_probe(45.0))
    assert not short.ok and any("too short" in p for p in short.problems)

    _write_cp(project, "assets", {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": False}}}}})
    bad = check_publish(project, probe_fn=_probe(62.4))
    assert not bad.ok and any("s01" in p for p in bad.problems)


def test_a_typed_line_left_out_of_the_captions_fails(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\nSealed with intention\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    result = check_captions(project)
    assert not result.ok and "Sealed with intention" in result.problems[0]


def test_a_clip_with_no_verdict_blocks_publish(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    (project / "renders").mkdir()
    (project / "renders" / "final.mp4").write_bytes(b"0")
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": {"status": "pass", "output_path": "renders/final.mp4"}})
    _write_cp(project, "assets", {"asset_manifest": {
        "assets": [{"id": "s01", "type": "video"}, {"id": "s02", "type": "video"}, {"id": "m1", "type": "music"}],
        "metadata": {"product_match": {"s01": {"matches_photo": True}}}}})
    result = check_publish(project, probe_fn=_probe(62.4))
    assert not result.ok and any("no product-match verdict: s02" in p for p in result.problems)


def test_only_a_real_true_verdict_counts_and_broken_checkpoints_fail_closed(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    (project / "renders").mkdir()
    (project / "renders" / "final.mp4").write_bytes(b"0")
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": {"status": "pass", "output_path": "renders/final.mp4"}})
    for verdict in ("false", "true", 1, None):
        _write_cp(project, "assets", {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": verdict}}}}})
        assert not check_publish(project, probe_fn=_probe(62.4)).ok, verdict
    (project / "checkpoint_assets.json").write_text("{broken")
    broken = check_publish(project, probe_fn=_probe(62.4))
    assert not broken.ok and "cannot be read" in broken.problems[0]
    (project / "checkpoint_edit.json").write_text("{broken")
    assert not check_captions(project).ok


def test_a_typed_line_shown_twice_fails(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\nSealed with intention\n")
    words = _words("Hand poured in Ohio", "Sealed with intention", "Hand poured in Ohio")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": words}}}})
    result = check_captions(project)
    assert not result.ok and "more often" in result.problems[0]


def test_duration_comes_from_the_video_stream_not_the_container(tmp_path, monkeypatch):
    import subprocess as sp

    from frameforge import checks

    fake = {"format": {"duration": "70.0"}, "streams": [
        {"codec_type": "video", "width": 1080, "height": 1920, "duration": "40.0"},
        {"codec_type": "audio", "duration": "70.0"}]}
    monkeypatch.setattr(checks.shutil, "which", lambda _n: "/usr/bin/ffprobe")
    monkeypatch.setattr(checks.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, stdout=json.dumps(fake)))
    monkeypatch.setattr(checks, "max_volume_db", lambda _p: -12.0)
    assert checks.probe(tmp_path / "x.mp4")["duration_seconds"] == 40.0


def test_a_render_outside_the_project_or_without_a_passing_review_is_refused(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    _write_cp(project, "assets", {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": True}}}}})
    elsewhere = tmp_path / "other.mp4"
    elsewhere.write_bytes(b"0")
    for path in ("../other.mp4", str(elsewhere)):
        _write_cp(project, "compose", {"render_report": {"outputs": [{"path": path}]}, "final_review": {"status": "pass", "output_path": path}})
        result = check_publish(project, probe_fn=_probe(62.4))
        assert not result.ok and "outside the project" in result.problems[0]
    (project / "renders").mkdir()
    (project / "renders" / "final.mp4").write_bytes(b"0")
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": {"status": "revise"}})
    result = check_publish(project, probe_fn=_probe(62.4))
    assert not result.ok and any("final_review" in p for p in result.problems)


def test_a_line_typed_twice_must_be_shown_twice(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Buy now\nHand poured in Ohio\nBuy now\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Buy now", "Hand poured in Ohio")}}}})
    result = check_captions(project)
    assert not result.ok and "Buy now" in result.problems[0]


def test_an_assets_field_that_is_not_a_list_blocks_publish(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    (project / "renders").mkdir()
    (project / "renders" / "final.mp4").write_bytes(b"0")
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": {"status": "pass", "output_path": "renders/final.mp4"}})
    _write_cp(project, "assets", {"asset_manifest": {"assets": {"s01": "video"},
                                                     "metadata": {"product_match": {"s01": {"matches_photo": True}}}}})
    result = check_publish(project, probe_fn=_probe(62.4))
    assert not result.ok and "not a list" in result.problems[0]


def test_a_passing_review_of_another_file_does_not_unlock_publish(tmp_path):
    project = tmp_path / "p"
    project.mkdir()
    (project / "on_screen_text.md").write_text("Hand poured in Ohio\n")
    _write_cp(project, "edit", {"edit_decisions": {"metadata": {"captions": {"words": _words("Hand poured in Ohio")}}}})
    _write_cp(project, "assets", {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": True}}}}})
    (project / "renders").mkdir()
    (project / "renders" / "final.mp4").write_bytes(b"0")
    for reviewed in (None, "renders/draft.mp4"):
        review = {"status": "pass"} if reviewed is None else {"status": "pass", "output_path": reviewed}
        _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]}, "final_review": review})
        result = check_publish(project, probe_fn=_probe(62.4))
        assert not result.ok and any("output_path" in p for p in result.problems)
    _write_cp(project, "compose", {"render_report": {"outputs": [{"path": "renders/final.mp4"}]},
                                   "final_review": {"status": "pass", "output_path": "./renders/final.mp4"}})
    assert check_publish(project, probe_fn=_probe(62.4)).ok
