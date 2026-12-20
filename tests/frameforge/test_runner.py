import json
import threading
import time

import pytest

from frameforge.runner import Runner
from tests.frameforge.conftest import make_video


def _start(env, inputs, monkeypatch, project_id="ad-01", budget=2.0):
    monkeypatch.setenv("FAKE_PROJECT_DIR", str(env["projects"] / project_id))
    r = Runner(project_id, state_dir=env["state"], projects_dir=env["projects"])
    r.start(title="Spell vials", brief="62 s TikTok ad", product_sheet=inputs["sheet"],
            on_screen_text=inputs["text"], photos=inputs["photos"], budget_usd=budget)
    return r


def _calls(r):
    path = r.project_dir / "fake_calls.jsonl"
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


def test_start_prepares_the_project_folder(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    assert (r.project_dir / "product_sheet.md").read_text().startswith("Matte gray-black wax")
    assert (r.project_dir / "on_screen_text.md").exists()
    photos = json.loads((r.project_dir / "assets/images/product/photos.json").read_text())["photos"]
    assert {p["photo_id"] for p in photos} == {"black-wax-vial", "herb-jar"}
    marker = json.loads((r.project_dir / "project.json").read_text())
    assert marker["pipeline_type"] == "product-ad" and marker["style_playbook"] == "apothecary-noir"


def test_full_run_from_one_command_with_outside_approvals(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    # a real 62 s vertical render, plus the artifacts the publish block reads
    render = make_video(r.project_dir / "renders/final.mp4", 62)
    monkeypatch.setenv("FAKE_RENDER", str(render))

    state = r.run()
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"
    assert json.loads((r.root / "pending.json").read_text())["stage"] == "proposal"

    for stage in ["proposal", "script", "scene_plan", "assets"]:
        r.queue.submit(stage, "approve", f"{stage} ok")
        state = r.run()
    assert state["waiting_for"] == "publish"

    # publish block needs matching clips and verbatim captions
    edit = json.loads((r.project_dir / "checkpoint_edit.json").read_text())
    words = []
    for line in ["Hand poured in Ohio", "Sealed with intention"]:
        toks = line.split()
        words += [{"word": t, "startMs": 0, "endMs": 1, "pageBreakAfter": i == len(toks) - 1} for i, t in enumerate(toks)]
    edit["artifacts"] = {"edit_decisions": {"metadata": {"captions": {"words": words}}}}
    (r.project_dir / "checkpoint_edit.json").write_text(json.dumps(edit))
    assets = json.loads((r.project_dir / "checkpoint_assets.json").read_text())
    assets["artifacts"] = {"asset_manifest": {"metadata": {"product_match": {"s01": {"matches_photo": True}}}}}
    (r.project_dir / "checkpoint_assets.json").write_text(json.dumps(assets))

    r.queue.submit("publish", "approve")
    state = r.run()
    assert state["status"] == "finished"

    calls = _calls(r)
    assert not any(c["has_secret"] for c in calls), "approval secret leaked to the director"
    assert calls[1]["session"] == "fake-session"  # later turns resume the same session
    assert "APPROVAL\nproject: ad-01\nstage: proposal\ndecision: approve" in calls[1]["prompt"]
    assert state["director_cost_usd"] > 0


def test_publish_is_refused_when_the_render_is_short(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    monkeypatch.setenv("FAKE_RENDER", str(make_video(r.project_dir / "renders/final.mp4", 30)))
    r.run()
    for stage in ["proposal", "script", "scene_plan", "assets"]:
        r.queue.submit(stage, "approve")
        r.run()
    r.queue.submit("publish", "approve")
    state = r.run()
    assert state["status"] == "awaiting_approval"
    assert any("too short" in p for p in state["detail"]["publish_blocked"])
    assert json.loads((r.project_dir / "checkpoint_publish.json").read_text())["status"] == "awaiting_human"


def test_a_director_that_approves_itself_is_stopped(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "cheat")
    r = _start(env, inputs, monkeypatch)
    state = r.run()
    assert state["status"] == "gate_violation"
    assert "proposal" in state["detail"]["stages"]


def test_a_forged_approval_file_does_not_unlock_a_gate(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    r.run()
    (r.queue.inbox / "x.json").write_text(json.dumps({
        "approval_id": "x", "project_id": "ad-01", "stage": "proposal", "decision": "approve",
        "notes": "", "approved_by": "director", "created_at": "now", "signature": "ab" * 32}))
    state = r.run()
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"
    assert len(_calls(r)) == 1


def test_budget_cap_stops_the_run_and_cannot_be_raised(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "spend")
    r = _start(env, inputs, monkeypatch)
    assert r.run()["status"] == "budget_reached"

    r2 = _start(env, inputs, monkeypatch, project_id="ad-02", budget=1.0)
    (r2.project_dir / "cost_log.json").write_text(json.dumps({"budget_total_usd": 50, "budget_spent_usd": 0}))
    assert r2.run()["status"] == "budget_tampered"


def test_stop_ends_a_running_turn_and_resume_carries_on(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "sleep")
    r = _start(env, inputs, monkeypatch)
    result = {}
    t = threading.Thread(target=lambda: result.update(r.run()))
    t.start()
    deadline = time.time() + 20
    while not _calls(r) and time.time() < deadline:
        time.sleep(0.2)
    r.request_stop()
    t.join(timeout=40)
    assert not t.is_alive()
    assert result["status"] == "stopped"

    monkeypatch.delenv("FAKE_MODE")
    state = r.run()  # resume from the last checkpoint
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"


def test_a_crashed_turn_is_retried_then_reported_as_stalled(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "crash")
    r = _start(env, inputs, monkeypatch)
    assert r.run()["status"] == "stalled"


def test_secrets_never_reach_runner_logs(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    r.run()
    text = "".join(p.read_text() for p in r.root.rglob("*") if p.is_file() and p.suffix in {".json", ".jsonl"})
    assert "fake-secret-SHOULDNOTLEAK123" not in text
    assert "[redacted]" in (r.root / "turns" / "0001.json").read_text()


def test_only_one_run_per_project_at_a_time(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    with r.lock():
        with pytest.raises(RuntimeError, match="already running"):
            r.run()


def test_an_unreadable_cost_log_stops_the_run(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    (r.project_dir / "cost_log.json").write_text("{truncated")
    assert r.run()["status"] == "budget_unreadable"
    assert _calls(r) == []


def test_a_second_resume_cannot_erase_a_stop_for_the_live_run(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    with r.lock():  # the live run holds the lock
        r.request_stop()
        with pytest.raises(RuntimeError, match="already running"):
            Runner("ad-01", state_dir=env["state"], projects_dir=env["projects"]).run()
        assert r.stop_requested()


def test_a_failed_stage_goes_back_to_the_owner_instead_of_looping(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    (r.project_dir / "checkpoint_proposal.json").write_text(json.dumps({
        "stage": "proposal", "status": "failed", "timestamp": "1", "error": "no image-to-video provider"}))
    state = r.run()
    assert state["status"] == "failed" and state["detail"]["stage"] == "proposal"
    assert _calls(r) == []

    r.queue.submit("proposal", "revise", "use the other provider")
    state = r.run()
    [call] = _calls(r)
    assert "failed and the owner asks you to try it again" in call["prompt"]
    assert "Do not write human_approved=True" in call["prompt"]
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"
