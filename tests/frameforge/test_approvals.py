import json

from frameforge.approvals import ApprovalQueue


def test_signed_approvals_round_trip_and_land_in_the_ledger(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    sent = q.submit("proposal", "approve", "looks good")
    assert [a.approval_id for a in q.pending()] == [sent.approval_id]
    assert q.take("script") is None
    taken = q.take("proposal")
    assert taken.approval_id == sent.approval_id
    assert q.pending() == []
    assert q.approved_stages() == {"proposal"}


def test_unsigned_or_forged_approvals_are_ignored(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    forged = {"approval_id": "x", "project_id": "p1", "stage": "proposal", "decision": "approve",
              "notes": "", "approved_by": "director", "created_at": "now", "signature": "00" * 32}
    (q.inbox / "forged.json").write_text(json.dumps(forged))
    (q.inbox / "junk.json").write_text("{not json")
    assert q.take("proposal") is None
    assert sorted(p.name for p in (q.inbox / "rejected").iterdir()) == ["forged.json", "junk.json"]


def test_tampering_with_a_signed_approval_breaks_it(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    q.submit("proposal", "revise", "change shot 2")
    path = next(q.inbox.glob("*.json"))
    data = json.loads(path.read_text())
    data["decision"] = "approve"
    path.write_text(json.dumps(data))
    assert q.take("proposal") is None


def test_an_approval_for_another_project_is_ignored(env):
    other = ApprovalQueue("p2", state_dir=env["state"])
    other.submit("proposal", "approve")
    mine = ApprovalQueue("p1", state_dir=env["state"])
    for f in other.inbox.glob("*.json"):
        f.rename(mine.inbox / f.name)
    assert mine.take("proposal") is None
