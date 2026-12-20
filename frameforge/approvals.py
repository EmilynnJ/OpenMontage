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
    inbox/rejected/                   bad signature, wrong project, bad JSON,
                                      replayed, or approving an old revision
    ledger.jsonl                      every approval the runner acted on

Each approval names the ``revision`` of the checkpoint the owner reviewed (a
hash of its artifacts, see :func:`checkpoint_revision`). An approval for a
revision the stage no longer has is refused, so an old "yes" can never unlock
a rewritten stage.

The secret: set ``FRAMEFORGE_APPROVAL_SECRET`` in the runner's environment.
Without it a secret is generated in the state folder for local use; set
``FRAMEFORGE_REQUIRE_APPROVAL_SECRET=1`` (the web worker does) to refuse that
fallback. The state folder must not be readable by the director's OS user for
the signature to mean anything; see frameforge/README.md.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import secrets
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from frameforge import validate_project_id

DECISIONS = ("approve", "revise", "reject")
SECRET_ENV = "FRAMEFORGE_APPROVAL_SECRET"
REQUIRE_SECRET_ENV = "FRAMEFORGE_REQUIRE_APPROVAL_SECRET"
_SIGNED_FIELDS = ("approval_id", "project_id", "stage", "decision", "notes", "approved_by", "created_at", "revision")
_FIELDS = (*_SIGNED_FIELDS, "signature")


def checkpoint_revision(checkpoint: Optional[dict[str, Any]]) -> str:
    """A short hash of a checkpoint's artifacts: what the owner reviewed."""
    artifacts = (checkpoint or {}).get("artifacts") or {}
    body = json.dumps(artifacts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:32]


def default_state_dir() -> Path:
    return Path(os.environ.get("FRAMEFORGE_STATE_DIR") or (Path.home() / ".frameforge" / "state"))


def load_secret(state_dir: Path) -> bytes:
    """Use FRAMEFORGE_APPROVAL_SECRET, or a generated secret kept in the state dir."""
    value = os.environ.get(SECRET_ENV)
    if value:
        return value.encode("utf-8")
    if os.environ.get(REQUIRE_SECRET_ENV, "").strip() not in ("", "0", "false", "no"):
        raise RuntimeError(f"{SECRET_ENV} must be set ({REQUIRE_SECRET_ENV} is on)")
    path = state_dir / ".approval_secret"
    if not path.exists():
        state_dir.mkdir(parents=True, exist_ok=True)
        tmp = state_dir / f".approval_secret.{os.getpid()}.{secrets.token_hex(4)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
        try:
            os.link(tmp, path)  # atomic: only the first writer's secret wins
        except FileExistsError:
            pass
        finally:
            os.unlink(tmp)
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
    revision: str = ""
    signature: str = ""

    def payload(self) -> bytes:
        body = {k: getattr(self, k) for k in _SIGNED_FIELDS}
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")

    def signed(self, secret: bytes) -> "Approval":
        sig = hmac.new(secret, self.payload(), hashlib.sha256).hexdigest()
        return Approval(**{**asdict(self), "signature": sig})

    def verify(self, secret: bytes) -> bool:
        expected = hmac.new(secret, self.payload(), hashlib.sha256).hexdigest()
        return isinstance(self.signature, str) and bool(self.signature) and hmac.compare_digest(expected, self.signature)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Any) -> Optional["Approval"]:
        """Build from decoded JSON, or None if any field is missing or not text."""
        if not isinstance(data, dict):
            return None
        values = {k: data.get(k, "") for k in _FIELDS}
        if not all(isinstance(v, str) for v in values.values()):
            return None
        return cls(**values)


class ApprovalQueue:
    def __init__(self, project_id: str, *, state_dir: Optional[Path] = None, secret: Optional[bytes] = None):
        self.project_id = validate_project_id(project_id)
        self.state_dir = state_dir or default_state_dir()
        self.root = self.state_dir / project_id
        self.inbox = self.root / "inbox"
        self.secret = secret or load_secret(self.state_dir)
        for sub in (self.inbox, self.inbox / "processed", self.inbox / "rejected"):
            sub.mkdir(parents=True, exist_ok=True)

    # ---- writing ----

    def submit(
        self, stage: str, decision: str, notes: str = "", approved_by: str = "owner", revision: str = "",
    ) -> Approval:
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}, got {decision!r}")
        if decision == "approve" and not revision:
            raise ValueError("an approval must name the checkpoint revision it approves")
        now = datetime.now(timezone.utc)
        approval = Approval(
            approval_id=uuid.uuid4().hex,
            project_id=self.project_id,
            stage=stage,
            decision=decision,
            notes=notes,
            approved_by=approved_by,
            created_at=now.isoformat(),
            revision=revision,
        ).signed(self.secret)
        name = f"{now.strftime('%Y%m%dT%H%M%S%fZ')}-{approval.approval_id[:8]}.json"
        tmp = self.inbox / f".{name}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(approval.to_dict(), f, indent=2)
        os.replace(tmp, self.inbox / name)
        return approval

    # ---- reading ----

    def _iter_inbox(self, folder: Optional[Path] = None) -> Iterator[tuple[Path, Optional[Approval]]]:
        for path in sorted((folder or self.inbox).glob("*.json")):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                yield path, None
                continue
            yield path, Approval.from_dict(data)

    def _valid(self, approval: Optional[Approval]) -> bool:
        return (
            approval is not None
            and approval.project_id == self.project_id
            and approval.decision in DECISIONS
            and approval.verify(self.secret)
        )

    def _reject(self, path: Path) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.replace(path, self.inbox / "rejected" / path.name)

    def pending(self) -> list[Approval]:
        """Valid waiting approvals. Invalid or replayed files are moved to inbox/rejected/."""
        used = self._ledger_ids()
        valid = []
        for path, approval in self._iter_inbox():
            if self._valid(approval) and approval.approval_id not in used:
                valid.append(approval)
            else:
                self._reject(path)
        return valid

    def take(self, stage: str, revision: Optional[str] = None) -> Optional[Approval]:
        """Use the oldest valid approval for ``stage`` and record it in the ledger.

        ``revision`` is the current checkpoint's revision: an ``approve`` for any
        other revision is stale and is rejected. Each approval id is used once.

        Claiming is crash-safe: the file is first moved into ``processed/``
        (atomic), then written to the ledger. A claim that was moved but never
        reached the ledger is finished on the next call instead of being lost.
        """
        recovered = self._recover_claimed(stage, revision)
        if recovered is not None:
            return recovered
        for approval in self.pending():
            if approval.stage != stage:
                continue
            path = self._inbox_path(approval)
            if path is None:
                continue
            if approval.decision == "approve" and revision is not None and approval.revision != revision:
                self._reject(path)
                continue
            claimed = self.inbox / "processed" / path.name
            try:
                os.replace(path, claimed)
            except FileNotFoundError:
                continue  # another reader claimed it first
            self._append_ledger(approval)
            return approval
        return None

    def _inbox_path(self, approval: Approval) -> Optional[Path]:
        for path, item in self._iter_inbox():
            if item is not None and item.approval_id == approval.approval_id:
                return path
        return None

    def _recover_claimed(self, stage: str, revision: Optional[str]) -> Optional[Approval]:
        used = self._ledger_ids()
        for _path, approval in self._iter_inbox(self.inbox / "processed"):
            if not self._valid(approval) or approval.approval_id in used or approval.stage != stage:
                continue
            if approval.decision == "approve" and revision is not None and approval.revision != revision:
                continue
            self._append_ledger(approval)
            return approval
        return None

    def _append_ledger(self, approval: Approval) -> None:
        line = json.dumps({**approval.to_dict(), "used_at": datetime.now(timezone.utc).isoformat()})
        with open(self.root / "ledger.jsonl", "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())

    def ledger(self) -> list[Approval]:
        path = self.root / "ledger.jsonl"
        if not path.exists():
            return []
        out = []
        seen = set()
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                approval = Approval.from_dict(json.loads(line))
            except ValueError:
                continue
            if self._valid(approval) and approval.approval_id not in seen:
                seen.add(approval.approval_id)
                out.append(approval)
        return out

    def _ledger_ids(self) -> set[str]:
        return {a.approval_id for a in self.ledger()}

    def latest(self, stage: str) -> Optional[Approval]:
        """The last decision the runner acted on for ``stage``."""
        for approval in reversed(self.ledger()):
            if approval.stage == stage:
                return approval
        return None

    def approved_stages(self) -> set[str]:
        return {a.stage for a in self.ledger() if a.decision == "approve"}
