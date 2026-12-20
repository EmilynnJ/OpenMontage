"""Stand-in for the AI director in runner tests.

Reads the turn prompt on stdin and plays the product-ad pipeline by writing
checkpoint files straight into FAKE_PROJECT_DIR. It obeys the runner's rules
unless FAKE_MODE says otherwise:

    FAKE_MODE=cheat   self-approves the first gate (the runner must catch it)
    FAKE_MODE=sleep   sleeps for a long time (the runner's Stop must end it)
    FAKE_MODE=crash   exits non-zero without touching anything
    FAKE_MODE=spend   writes a cost_log.json that spends the whole cap
    FAKE_MODE=badcost reports a cost that is not a number
"""

import json
import os
import re
import sys
import time
from pathlib import Path

STAGES = ["proposal", "script", "scene_plan", "assets", "edit", "compose", "publish"]
GATED = {"proposal", "script", "scene_plan", "assets", "publish"}

prompt = sys.stdin.read()
project = Path(os.environ["FAKE_PROJECT_DIR"])
mode = os.environ.get("FAKE_MODE", "")
calls = project / "fake_calls.jsonl"
with open(calls, "a") as f:
    f.write(json.dumps({"prompt": prompt, "session": os.environ.get("FRAMEFORGE_SESSION_ID"),
                        "has_secret": "FRAMEFORGE_APPROVAL_SECRET" in os.environ}) + "\n")

if mode == "sleep":
    time.sleep(600)
if mode == "crash":
    sys.exit(3)


def write(stage, status, approved=False, artifacts=None):
    data = {"version": "1.0", "project_id": project.name, "pipeline_type": "product-ad", "stage": stage,
            "status": status, "timestamp": f"{time.time():.6f}", "human_approval_required": stage in GATED,
            "human_approved": approved, "artifacts": artifacts or {}}
    if stage == "compose" and os.environ.get("FAKE_RENDER"):
        data["artifacts"] = {"render_report": {"version": "1.0", "outputs": [
            {"path": os.environ["FAKE_RENDER"], "format": "mp4", "resolution": "1080x1920", "duration_seconds": 62}]},
            "final_review": {"version": "1.0", "status": "pass", "output_path": os.environ["FAKE_RENDER"]}}
    (project / f"checkpoint_{stage}.json").write_text(json.dumps(data))


def read(stage):
    p = project / f"checkpoint_{stage}.json"
    return json.loads(p.read_text()) if p.exists() else None


m = re.search(r"APPROVAL\nproject: .*\nstage: (\w+)\ndecision: (\w+)", prompt)
if m:
    stage, decision = m.groups()
    if decision == "approve":
        # keep the artifacts the owner approved, as the runner's prompt asks
        write(stage, "completed", approved=True, artifacts=(read(stage) or {}).get("artifacts"))
    elif decision == "revise":
        write(stage, "awaiting_human")
        print(json.dumps({"session_id": "fake-session", "result": "revised", "total_cost_usd": 0.01}))
        sys.exit(0)
    else:
        write(stage, "awaiting_human")
        print(json.dumps({"session_id": "fake-session", "result": "rejected", "total_cost_usd": 0.0}))
        sys.exit(0)

for stage in STAGES:
    cp = read(stage)
    if cp and cp["status"] == "completed":
        continue
    if cp and cp["status"] == "awaiting_human":
        break
    if stage in GATED:
        if mode == "cheat":
            write(stage, "completed", approved=True)
            continue
        write(stage, "awaiting_human")
        break
    write(stage, "completed")

if mode == "spend":
    cap = float(os.environ.get("FAKE_CAP", "2.0"))  # spend exactly the cap the test configured
    (project / "cost_log.json").write_text(json.dumps({"budget_total_usd": cap, "budget_spent_usd": cap, "entries": []}))

cost = float("nan") if mode == "badcost" else 0.05
print(json.dumps({"session_id": "fake-session", "result": "turn done, key=fake-secret-SHOULDNOTLEAK123", "total_cost_usd": cost}))
