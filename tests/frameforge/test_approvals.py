import json

import pytest

from frameforge.approvals import ApprovalQueue


def test_signed_approvals_round_trip_and_land_in_the_ledger(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    sent = q.submit("proposal", "approve", "looks good", revision="r1")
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
    (q.inbox / "unsigned.json").write_text(json.dumps({**forged, "approval_id": "y", "signature": ""}))
    (q.inbox / "junk.json").write_text("{not json")
    assert q.take("proposal") is None
    assert sorted(p.name for p in (q.inbox / "rejected").iterdir()) == ["forged.json", "junk.json", "unsigned.json"]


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
    other.submit("proposal", "approve", revision="r1")
    mine = ApprovalQueue("p1", state_dir=env["state"])
    for f in other.inbox.glob("*.json"):
        f.rename(mine.inbox / f.name)
    assert mine.take("proposal") is None


def test_malformed_inbox_files_are_rejected_not_fatal(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    good = q.submit("proposal", "approve", revision="r1")
    bad_values = [[], 7, {"approval_id": "y", "signature": []}, {"approval_id": 3, "signature": "00"}]
    for i, value in enumerate(bad_values):
        (q.inbox / f"bad{i}.json").write_text(json.dumps(value))
    assert [a.approval_id for a in q.pending()] == [good.approval_id]
    assert len(list((q.inbox / "rejected").iterdir())) == len(bad_values)


def test_an_approval_is_used_once_and_only_for_its_revision(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    q.submit("proposal", "approve", revision="old")
    assert q.take("proposal", revision="new") is None  # stale: rejected
    fresh = q.submit("proposal", "approve", revision="new")
    assert q.take("proposal", revision="new").approval_id == fresh.approval_id
    assert q.take("proposal", revision="new") is None
    with pytest.raises(ValueError):
        q.submit("proposal", "approve")  # an approval must name what it approves


def test_a_claim_interrupted_before_the_ledger_is_finished_later(env):
    q = ApprovalQueue("p1", state_dir=env["state"])
    sent = q.submit("script", "approve", revision="r1")
    path = next(q.inbox.glob("*.json"))
    path.rename(q.inbox / "processed" / path.name)  # crash after the move, before the ledger
    assert q.take("script", revision="r1").approval_id == sent.approval_id
    assert [a.approval_id for a in q.ledger()] == [sent.approval_id]
    assert q.take("script", revision="r1") is None


def test_project_ids_cannot_be_paths(env):
    for bad in ("../x", "/etc", "a/b", ".."):
        with pytest.raises(ValueError):
            ApprovalQueue(bad, state_dir=env["state"])


def test_a_signature_that_is_not_text_is_rejected():
    from frameforge.approvals import Approval

    a = Approval("i", "p1", "proposal", "approve", "", "owner", "now", "r1", signature=[])  # type: ignore[arg-type]
    assert a.verify(b"k") is False
