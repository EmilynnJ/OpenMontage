"""Signed approval queue for unattended runs.

Approvals come from outside the AI director (the web app, a phone, a command)
and are written into a per-project inbox *outside* the OpenMontage project
folder. Each approval is signed with HMAC-SHA256 using
``FRAMEFORGE_APPROVAL_SECRET``. The runner strips that secret from the
director's environment, so a director that writes its own "approval" file
produces an unsigned file that is ignored and moved to ``inbox/rejected/``.

Layout under ``<state_dir>/<project_id>/``::

    inbox/<timestamp>-<id>.json       waiting approvals
    inbox/processed/                  approvals the runner has used
    inbox/rejected/                   bad signature, wrong project, bad JSON
    ledger.jsonl                      every approval the runner acted on
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

DECISIONS = ("approve", "revise", "reject")
SECRET_ENV = "FRAMEFORGE_APPROVAL_SECRET"
_SIGNED_FIELDS = ("approval_id", "project_id", "stage", "decision", "notes", "approved_by", "created_at")


def default_state_dir() -> Path:
    return Path(os.environ.get("FRAMEFORGE_STATE_DIR") or (Path.home() / ".frameforge" / "state"))


def load_secret(state_dir: Path) -> bytes:
    """Use FRAMEFORGE_APPROVAL_SECRET, or a generated secret kept in the state dir."""
    value = os.environ.get(SECRET_ENV)
    if value:
        return value.encode("utf-8")
    path = state_dir / ".approval_secret"
    if not path.exists():
        state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    return path.read_text().strip().encode("utf-8")


@dataclass(frozen=True)
class Approval:
    approval_id: str
    project_id: str
    stage: str
    decision: str
    notes: str
    approved_by: str
    created_at: str
    signature: str = ""

    def payload(self) -> bytes:
        body = {k: getattr(self, k) for k in _SIGNED_FIELDS}
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def signed(self, secret: bytes) -> "Approval":
        sig = hmac.new(secret, self.payload(), hashlib.sha256).hexdigest()
        return Approval(**{**asdict(self), "signature": sig})

    def verify(self, secret: bytes) -> bool:
        expected = hmac.new(secret, self.payload(), hashlib.sha256).hexdigest()
        return bool(self.signature) and hmac.compare_digest(expected, self.signature)

    def to_dict(self) -> dict:
        return asdict(self)


class ApprovalQueue:
    def __init__(self, project_id: str, *, state_dir: Optional[Path] = None, secret: Optional[bytes] = None):
        self.project_id = project_id
        self.state_dir = state_dir or default_state_dir()
        self.root = self.state_dir / project_id
        self.inbox = self.root / "inbox"
        self.secret = secret or load_secret(self.state_dir)
        for sub in (self.inbox, self.inbox / "processed", self.inbox / "rejected"):
            sub.mkdir(parents=True, exist_ok=True)

    # ---- writing ----

    def submit(self, stage: str, decision: str, notes: str = "", approved_by: str = "owner") -> Approval:
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got {decision!r}")
        now = datetime.now(timezone.utc)
        approval = Approval(
            approval_id=uuid.uuid4().hex,
            project_id=self.project_id,
            stage=stage,
            decision=decision,
            notes=notes,
            approved_by=approved_by,
            created_at=now.isoformat(),
        ).signed(self.secret)
        name = f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{approval.approval_id[:8]}.json"
        tmp = self.inbox / f".{name}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(approval.to_dict(), f, indent=2)
        os.replace(tmp, self.inbox / name)
        return approval

    # ---- reading ----

    def _iter_inbox(self) -> Iterator[tuple[Path, Optional[Approval]]]:
        for path in sorted(self.inbox.glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                approval = Approval(**{k: data.get(k, "") for k in (*_SIGNED_FIELDS, "signature")})
            except (OSError, json.JSONDecodeError, TypeError):
                yield path, None
                continue
            yield path, approval

    def _valid(self, approval: Optional[Approval]) -> bool:
        return (
            approval is not None
            and approval.project_id == self.project_id
            and approval.decision in DECISIONS
            and approval.verify(self.secret)
        )

    def pending(self) -> list[Approval]:
        """Valid waiting approvals. Invalid files are moved to inbox/rejected/."""
        valid = []
        for path, approval in self._iter_inbox():
            if self._valid(approval):
                valid.append(approval)
            else:
                os.replace(path, self.inbox / "rejected" / path.name)
        return valid

    def take(self, stage: str) -> Optional[Approval]:
        """Pop the oldest valid approval for ``stage`` and record it in the ledger."""
        self.pending()  # sweep invalid files first
        for path, approval in self._iter_inbox():
            if self._valid(approval) and approval.stage == stage:
                self._append_ledger(approval)
                os.replace(path, self.inbox / "processed" / path.name)
                return approval
        return None

    def _append_ledger(self, approval: Approval) -> None:
        line = json.dumps({**approval.to_dict(), "used_at": datetime.now(timezone.utc).isoformat()})
        with open(self.root / "ledger.jsonl", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def ledger(self) -> list[Approval]:
        path = self.root / "ledger.jsonl"
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            data = json.loads(line)
            approval = Approval(**{k: data.get(k, "") for k in (*_SIGNED_FIELDS, "signature")})
            if self._valid(approval):
                out.append(approval)
        return out

    def approved_stages(self) -> set[str]:
        return {a.stage for a in self.ledger() if a.decision == "approve"}
