"""What the worker is doing and has found, shared with the dashboard through SQLite."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from netops.agent import Diagnosis, Investigation
from netops.simulator import Alarm


class State(StrEnum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Step(BaseModel):
    name: str
    args: dict


class Record(BaseModel):
    alarm: Alarm
    agent: str
    state: State
    received_at: datetime
    finished_at: datetime | None = None
    diagnosis: Diagnosis | None = None
    unverified_sources: list[str] = []
    cost_usd: float | None = None
    error: str | None = None
    steps: list[Step] = []


SCHEMA = """
CREATE TABLE IF NOT EXISTS investigations (
    alarm_id TEXT PRIMARY KEY,
    alarm TEXT NOT NULL,
    agent TEXT NOT NULL,
    state TEXT NOT NULL,
    received_at TEXT NOT NULL,
    finished_at TEXT,
    diagnosis TEXT,
    unverified_sources TEXT NOT NULL DEFAULT '[]',
    cost_usd REAL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alarm_id TEXT NOT NULL,
    name TEXT NOT NULL,
    args TEXT NOT NULL
);
"""


class InvestigationStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript(SCHEMA)

    def start(self, alarm: Alarm, agent: str) -> bool:
        """False if this alarm was already handled. Kafka may deliver a message twice, and one
        that was cut short by a crash starts again from zero."""
        with self._connect() as db:
            found = db.execute(
                "SELECT state FROM investigations WHERE alarm_id = ?", (alarm.id,)
            ).fetchone()
            if found and found["state"] != State.RUNNING:
                return False
            db.execute("DELETE FROM steps WHERE alarm_id = ?", (alarm.id,))
            db.execute(
                "INSERT OR REPLACE INTO investigations"
                " (alarm_id, alarm, agent, state, received_at) VALUES (?, ?, ?, ?, ?)",
                (alarm.id, alarm.model_dump_json(), agent, State.RUNNING, _now()),
            )
        return True

    def add_step(self, alarm_id: str, name: str, args: dict) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO steps (alarm_id, name, args) VALUES (?, ?, ?)",
                (alarm_id, name, json.dumps(args)),
            )

    def finish(self, alarm_id: str, result: Investigation) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE investigations SET state = ?, finished_at = ?, diagnosis = ?,"
                " unverified_sources = ?, cost_usd = ? WHERE alarm_id = ?",
                (
                    State.DONE,
                    _now(),
                    result.diagnosis.model_dump_json(),
                    json.dumps(result.unverified_sources),
                    result.usage.cost_usd,
                    alarm_id,
                ),
            )

    def fail(self, alarm_id: str, error: str) -> None:
        with self._connect() as db:
            db.execute(
                "UPDATE investigations SET state = ?, finished_at = ?, error = ?"
                " WHERE alarm_id = ?",
                (State.FAILED, _now(), error, alarm_id),
            )

    def list(self) -> list[Record]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM investigations ORDER BY received_at").fetchall()
            steps = db.execute("SELECT * FROM steps ORDER BY id").fetchall()
        return [
            Record(
                alarm=Alarm.model_validate_json(row["alarm"]),
                agent=row["agent"],
                state=row["state"],
                received_at=row["received_at"],
                finished_at=row["finished_at"],
                diagnosis=row["diagnosis"] and Diagnosis.model_validate_json(row["diagnosis"]),
                unverified_sources=json.loads(row["unverified_sources"]),
                cost_usd=row["cost_usd"],
                error=row["error"],
                steps=[
                    Step(name=s["name"], args=json.loads(s["args"]))
                    for s in steps
                    if s["alarm_id"] == row["alarm_id"]
                ],
            )
            for row in rows
        ]

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()


def _now() -> str:
    return datetime.now(UTC).isoformat()
