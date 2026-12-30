"""MCP server for one evaluation scenario, started by `claude_code.py`."""

import sys
from pathlib import Path

from netops.hard_scenarios import HARD_SCENARIOS
from netops.proposals import ProposalStore
from netops.scenarios import SCENARIOS
from netops.server import build_server


def main() -> None:
    scenario_id, database = sys.argv[1:]
    case = next(c for c in SCENARIOS + HARD_SCENARIOS if c.id == scenario_id)
    build_server(ProposalStore(Path(database), case.world)).run()


if __name__ == "__main__":
    main()
