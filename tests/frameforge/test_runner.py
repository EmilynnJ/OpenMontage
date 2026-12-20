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

    for stage in ["proposal", "script", "scene_plan"]:
        r.submit_approval(stage, "approve", f"{stage} ok")
        state = r.run()
    assert state["waiting_for"] == "assets"

    # the asset gate: the director has recorded a verdict for every clip
    assets = json.loads((r.project_dir / "checkpoint_assets.json").read_text())
    assets["artifacts"] = {"asset_manifest": {
        "assets": [{"id": "s01", "type": "video", "path": "assets/video/s01.mp4"}],
        "metadata": {"product_match": {"s01": {"matches_photo": True}}}}}
    (r.project_dir / "checkpoint_assets.json").write_text(json.dumps(assets))
    assert json.loads((r.root / "pending.json").read_text())["stage"] == "assets"
    r.submit_approval("assets", "approve", "clips match")
    state = r.run()
    assert state["waiting_for"] == "publish"

    # publish block needs verbatim captions
    edit = json.loads((r.project_dir / "checkpoint_edit.json").read_text())
    words = []
    for line in ["Hand poured in Ohio", "Sealed with intention"]:
        toks = line.split()
        words += [{"word": t, "startMs": 0, "endMs": 1, "pageBreakAfter": i == len(toks) - 1} for i, t in enumerate(toks)]
    edit["artifacts"] = {"edit_decisions": {"metadata": {"captions": {"words": words}}}}
    (r.project_dir / "checkpoint_edit.json").write_text(json.dumps(edit))

    r.submit_approval("publish", "approve")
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
        r.submit_approval(stage, "approve")
        r.run()
    r.submit_approval("publish", "approve")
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
    monkeypatch.setenv("FAKE_CAP", "1.5")
    r = _start(env, inputs, monkeypatch, budget=1.5)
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

    r.submit_approval("proposal", "revise", "use the other provider")
    state = r.run()
    [call] = _calls(r)
    assert "failed and the owner asks you to try it again" in call["prompt"]
    assert "Do not write human_approved=True" in call["prompt"]
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"


def test_an_approval_for_an_older_revision_does_not_unlock_the_rewritten_stage(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    r.run()
    old = r.submit_approval("proposal", "approve", "the first version is fine")
    # the stage is rewritten after the owner looked at it
    cp = json.loads((r.project_dir / "checkpoint_proposal.json").read_text())
    cp["artifacts"] = {"proposal_packet": {"concept_options": ["something else"]}}
    (r.project_dir / "checkpoint_proposal.json").write_text(json.dumps(cp))
    state = r.run()
    assert state["status"] == "awaiting_approval" and state["waiting_for"] == "proposal"
    assert len(_calls(r)) == 1
    assert any(old.approval_id[:8] in p.name for p in (r.queue.inbox / "rejected").iterdir())


def test_editing_an_approved_stage_afterwards_is_a_gate_violation(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    r.run()
    r.submit_approval("proposal", "approve")
    r.run()
    cp = json.loads((r.project_dir / "checkpoint_proposal.json").read_text())
    assert cp["status"] == "completed"
    cp["artifacts"] = {"proposal_packet": {"budget_cap_usd": 500}}
    (r.project_dir / "checkpoint_proposal.json").write_text(json.dumps(cp))
    state = r.run()
    assert state["status"] == "gate_violation" and state["detail"]["stages"] == ["proposal"]


def test_a_used_approval_cannot_be_replayed(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    r.run()
    r.submit_approval("proposal", "approve")
    r.run()
    used = next((r.queue.inbox / "processed").glob("*.json"))
    (r.queue.inbox / used.name).write_bytes(used.read_bytes())
    assert r.queue.pending() == []
    assert (r.queue.inbox / "rejected" / used.name).exists()


def test_bad_project_ids_budgets_and_pipelines_are_refused(env, inputs, monkeypatch):
    for bad in ("../escape", "/abs", "a/b", ".hidden", ""):
        with pytest.raises(ValueError):
            Runner(bad, state_dir=env["state"], projects_dir=env["projects"])
    with pytest.raises(ValueError):
        _start(env, inputs, monkeypatch, project_id="nan-budget", budget=float("nan"))
    r = Runner("bad-pipe", state_dir=env["state"], projects_dir=env["projects"])
    with pytest.raises(RuntimeError, match="gate policy"):
        r.start(title="x", brief="", product_sheet=inputs["sheet"], on_screen_text=inputs["text"],
                photos=inputs["photos"], budget_usd=1.0, pipeline="no-such-pipeline")
    assert not (env["projects"] / "bad-pipe").exists()


def test_a_turn_whose_cost_cannot_be_read_stops_the_run(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_MODE", "badcost")
    r = _start(env, inputs, monkeypatch)
    state = r.run()
    assert state["status"] == "budget_unreadable"
    assert len(_calls(r)) <= 2  # the turn and at most one session retry


def test_the_director_budget_is_its_own_cap(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_PROJECT_DIR", str(env["projects"] / "dir-cap"))
    r = Runner("dir-cap", state_dir=env["state"], projects_dir=env["projects"])
    r.start(title="x", brief="", product_sheet=inputs["sheet"], on_screen_text=inputs["text"],
            photos=inputs["photos"], budget_usd=2.0, director_budget_usd=0.08)
    state = r.run()
    assert state["status"] == "awaiting_approval"  # the first turn ran
    r.submit_approval("proposal", "approve")
    assert r.run()["status"] == "director_budget_reached"


def test_director_output_is_checked_before_it_is_kept(monkeypatch, tmp_path):
    from frameforge import director

    monkeypatch.setenv("FRAMEFORGE_DIRECTOR_CMD", "python3 -c \"import sys; print(sys.argv)\"")
    monkeypatch.setenv("FRAMEFORGE_TEST_TOKEN", "topsecretvalue123")
    script = tmp_path / "d.py"
    script.write_text(
        "import json, sys\n"
        "sys.stderr.write('x' * 5000 + 'topsecretvalue123')\n"
        "print(json.dumps({'session_id': '../topsecretvalue123', 'result': 'ok', 'total_cost_usd': 'lots'}))\n"
    )
    monkeypatch.setenv("FRAMEFORGE_DIRECTOR_CMD", f"python3 {script}")
    result = director.run_turn("hi", system_prompt="", session_id="keep-me", cwd=tmp_path, timeout_seconds=30)
    assert result.session_id == "keep-me"  # a malformed id is not stored
    assert not result.cost_valid and not result.ok and result.cost_usd == 0.0
    assert "topsecretvalue123" not in result.stderr and result.stderr.endswith("[redacted]")


def test_a_short_turn_timeout_is_honoured(monkeypatch, tmp_path):
    from frameforge import director

    monkeypatch.setenv("FRAMEFORGE_DIRECTOR_CMD", "sleep 30")
    start = time.monotonic()
    result = director.run_turn("hi", system_prompt="", session_id=None, cwd=tmp_path, timeout_seconds=1)
    assert time.monotonic() - start < 10 and not result.ok


def test_the_state_folder_is_kept_from_the_director(tmp_path, monkeypatch):
    from frameforge import director

    monkeypatch.delenv("FRAMEFORGE_DIRECTOR_CMD", raising=False)
    env = director.director_env({"FRAMEFORGE_STATE_DIR": str(tmp_path), "PATH": "/bin"})
    assert "FRAMEFORGE_STATE_DIR" not in env
    cmd = director.build_command("rules", None, tmp_path)
    deny = cmd[cmd.index("--disallowedTools") + 1:]
    assert f"Read(/{tmp_path.resolve()}/**)" in deny and f"Edit(/{tmp_path.resolve()}/**)" in deny


def test_a_stop_pressed_while_a_run_is_starting_is_kept(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    asked = time.time() - 1  # the web app asked for this run a moment ago
    r.request_stop()  # Stop lands before the run takes its lock
    assert r.run(requested_at=asked)["status"] == "stopped"
    assert _calls(r) == []
    # an old Stop from before a later request is cleared
    assert r.run(requested_at=time.time() + 1)["status"] == "awaiting_approval"


def test_two_starts_for_one_project_cannot_both_win(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)
    with pytest.raises(RuntimeError, match="already exists"):
        _start(env, inputs, monkeypatch)
    with r.lock():  # a start already holds the project
        with pytest.raises(RuntimeError, match="already running"):
            r.start(title="x", brief="", product_sheet=inputs["sheet"], on_screen_text=inputs["text"],
                    photos=inputs["photos"], budget_usd=1.0)


def test_a_null_total_cost_falls_back_to_cost_usd():
    from frameforge.director import _parse_cost

    assert _parse_cost({"total_cost_usd": None, "cost_usd": 0.25}) == (0.25, True)
    assert _parse_cost({}) == (0.0, True)


def test_a_manifest_that_breaks_mid_run_stops_it_cleanly(env, inputs, monkeypatch):
    r = _start(env, inputs, monkeypatch)

    def broken(_pipeline):
        raise RuntimeError("cannot read the gate policy for pipeline 'product-ad': gone")

    monkeypatch.setattr(r, "_gated_stages", broken)
    state = r.run()
    assert state["status"] == "gate_policy_unreadable"
    assert r.load_state()["status"] == "gate_policy_unreadable"


def test_a_turn_killed_at_its_deadline_is_never_ok_even_if_it_exits_cleanly(monkeypatch, tmp_path):
    import shlex
    import sys

    from frameforge import director

    script = tmp_path / "polite.py"
    script.write_text(
        "import json, signal, sys, time\n"
        "def bye(*_):\n"
        "    print(json.dumps({'session_id': 'abc', 'result': 'done', 'total_cost_usd': 0}))\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, bye)\n"
        "time.sleep(30)\n"
    )
    monkeypatch.setenv("FRAMEFORGE_DIRECTOR_CMD", shlex.join([sys.executable, str(script)]))
    result = director.run_turn("hi", system_prompt="", session_id=None, cwd=tmp_path, timeout_seconds=1)
    assert result.timed_out and not result.ok


def test_a_failed_start_leaves_nothing_behind_and_can_be_retried(env, inputs, monkeypatch):
    monkeypatch.setenv("FAKE_PROJECT_DIR", str(env["projects"] / "ad-retry"))
    r = Runner("ad-retry", state_dir=env["state"], projects_dir=env["projects"])
    kwargs = dict(title="t", brief="b", on_screen_text=inputs["text"], photos=inputs["photos"], budget_usd=2.0)
    with pytest.raises(FileNotFoundError):
        r.start(product_sheet=inputs["sheet"].with_name("missing.md"), **kwargs)
    assert not r.project_dir.exists()
    # A photo that cannot be prepared fails after init: the half-made project is removed.
    (inputs["photos"] / "broken.jpg").write_bytes(b"not an image")
    with pytest.raises(Exception):
        r.start(product_sheet=inputs["sheet"], **kwargs)
    assert not r.project_dir.exists() and not r.load_state()
    (inputs["photos"] / "broken.jpg").unlink()
    assert r.start(product_sheet=inputs["sheet"], **kwargs)["status"] == "ready"


def test_status_survives_the_pending_snapshot_vanishing(env, inputs, monkeypatch):
    import builtins

    r = _start(env, inputs, monkeypatch, project_id="ad-race")
    (r.root / "pending.json").write_text("{}")
    real_open = builtins.open

    def vanishing_open(path, *a, **k):
        if str(path).endswith("pending.json"):
            raise FileNotFoundError(path)
        return real_open(path, *a, **k)

    monkeypatch.setattr(builtins, "open", vanishing_open)
    assert r.status()["pending"] is None
