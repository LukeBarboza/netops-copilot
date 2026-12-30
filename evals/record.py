"""Record real investigations of the demo alarms, for the demo that needs no API key.

Uses your Claude Code login: python evals/record.py
"""

import asyncio
import json
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from netops import claude_code
from netops.agent import DEFAULT_MODEL
from netops.proposals import ProposalStore
from netops.recorded import RECORDINGS
from netops.scenarios import SCENARIOS
from netops.simulator import DEFAULT_WORLD


async def main() -> None:
    RECORDINGS.mkdir(exist_ok=True)
    cases = [c for c in SCENARIOS if c.world is DEFAULT_WORLD]
    with tempfile.TemporaryDirectory() as folder:
        # One shared store, in feed order, so proposal numbers match when they are replayed.
        store = ProposalStore(Path(folder) / "state.db")
        for case in cases:
            steps = []
            result = await claude_code.investigate(
                case,
                store,
                DEFAULT_MODEL,
                lambda name, args, steps=steps: steps.append({"name": name, "args": args}),
            )
            recording = {
                "model": DEFAULT_MODEL,
                "recorded_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "steps": steps,
                "diagnosis": result.diagnosis.model_dump(mode="json"),
            }
            path = RECORDINGS / f"{case.alarm_id}.json"
            path.write_text(json.dumps(recording, indent=2) + "\n", encoding="utf-8")
            print(case.alarm_id, result.diagnosis.root_cause, len(steps), "steps")


if __name__ == "__main__":
    asyncio.run(main())
