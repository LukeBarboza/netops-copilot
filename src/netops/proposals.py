"""Fixes the agent may propose and only a person may approve.

The agent's process and the operator's terminal share a small SQLite file. The network
state is derived from the approved actions in it, so nothing changes without an approval.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from netops.simulator import DEFAULT_WORLD, Action, Network, NetworkError, World


class Status(StrEnum):
    PENDING = "pending"
    REJECTED = "rejected"
    APPROVED = "approved"


class Outcome(StrEnum):
    RESOLVED = "resolved"
    NOT_RESOLVED = "not_resolved"
    MADE_WORSE = "made_worse"
    AWAITING_TECHNICIAN = "awaiting_technician"


class Proposal(BaseModel):
    id: int
    alarm_id: str
    action: Action
    reason: str
    status: Status
    created_at: datetime
    decided_at: datetime | None = None
    decided_by: str | None = None
    outcome: Outcome | None = None


SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alarm_id TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    outcome TEXT
)"""


class ProposalStore:
    def __init__(self, path: Path, world: World = DEFAULT_WORLD) -> None:
        self._path = path
        self._world = world
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(SCHEMA)

    def network(self) -> Network:
        """The network as it is now, after every approved action."""
        rows = self._select("WHERE status = ? ORDER BY decided_at, id", Status.APPROVED)
        return Network([p.action for p in rows], self._world)

    def propose(self, alarm_id: str, action: Action, reason: str) -> Proposal:
        network = self.network()
        if alarm_id not in {alarm.id for alarm in network.alarms()}:
            raise NetworkError(f"No active alarm: {alarm_id!r}")
        network.validate(action)
        for pending in self.list(Status.PENDING):
            if (pending.alarm_id, pending.action) == (alarm_id, action):
                return pending
        with self._connect() as db:
            cursor = db.execute(
                "INSERT INTO proposals (alarm_id, action, reason, status, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (alarm_id, action.model_dump_json(), reason, Status.PENDING, _now()),
            )
        return self.get(cursor.lastrowid)

    def approve(self, proposal_id: int, operator: str) -> Proposal:
        proposal = self.get(proposal_id)
        before = self.network()
        if proposal.status is Status.PENDING and proposal.alarm_id not in {
            alarm.id for alarm in before.alarms()
        }:
            raise NetworkError(f"{proposal.alarm_id} is no longer active. Reject this proposal.")
        self._decide(proposal_id, Status.APPROVED, operator)
        outcome = _verify(proposal, before, self.network())
        with self._connect() as db:
            db.execute("UPDATE proposals SET outcome = ? WHERE id = ?", (outcome, proposal_id))
        return self.get(proposal_id)

    def reject(self, proposal_id: int, operator: str) -> Proposal:
        self.get(proposal_id)
        self._decide(proposal_id, Status.REJECTED, operator)
        return self.get(proposal_id)

    def get(self, proposal_id: int) -> Proposal:
        found = self._select("WHERE id = ?", proposal_id)
        if not found:
            raise NetworkError(f"Unknown proposal: {proposal_id}")
        return found[0]

    def list(self, status: Status | None = None) -> list[Proposal]:
        if status is None:
            return self._select("ORDER BY id")
        return self._select("WHERE status = ? ORDER BY id", status)

    def _decide(self, proposal_id: int, status: Status, operator: str) -> None:
        # The status check is part of the update, so two operators cannot both decide.
        with self._connect() as db:
            changed = db.execute(
                "UPDATE proposals SET status = ?, decided_at = ?, decided_by = ?"
                " WHERE id = ? AND status = ?",
                (status, _now(), operator, proposal_id, Status.PENDING),
            ).rowcount
        if not changed:
            raise NetworkError(f"Proposal {proposal_id} was already decided")

    def _select(self, where: str, *values) -> list[Proposal]:
        with self._connect() as db:
            rows = db.execute(f"SELECT * FROM proposals {where}", values).fetchall()
        return [
            Proposal.model_validate({**row, "action": Action.model_validate_json(row["action"])})
            for row in rows
        ]

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._path)
        db.row_factory = lambda cursor, row: {
            column[0]: value for column, value in zip(cursor.description, row, strict=True)
        }
        try:
            with db:
                yield db
        finally:
            db.close()


def _verify(proposal: Proposal, before: Network, after: Network) -> Outcome:
    """Check the network itself instead of assuming that the action worked."""
    if after.reachable_devices() < before.reachable_devices():
        return Outcome.MADE_WORSE
    if proposal.alarm_id not in {alarm.id for alarm in after.alarms()}:
        return Outcome.RESOLVED
    if proposal.action.is_site_visit:
        return Outcome.AWAITING_TECHNICIAN
    return Outcome.NOT_RESOLVED


def _now() -> str:
    return datetime.now(UTC).isoformat()
