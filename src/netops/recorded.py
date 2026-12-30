"""Replay a recorded investigation, so the demo runs without an API key.

Only Claude's decisions are recorded. Every tool call runs again on the live MCP server, so
the search, the diagnostics and the proposal are real.
"""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

from mcp import Client

from netops.agent import AgentError, Diagnosis, Investigation, Usage

RECORDINGS = Path(__file__).parent / "recordings"


async def replay(
    alarm_id: str,
    mcp: Client,
    *,
    on_tool_call: Callable[[str, dict], None] = lambda name, args: None,
    pause: float = 0.7,
) -> Investigation:
    try:
        recording = json.loads((RECORDINGS / f"{Path(alarm_id).name}.json").read_text("utf-8"))
    except FileNotFoundError:
        raise AgentError(f"No recording for {alarm_id}. Set NETOPS_AGENT=api.") from None

    usage = Usage()
    retrieved: set[str] = set()
    proposal_ids: list[int] = []
    for step in recording["steps"]:
        await asyncio.sleep(pause)
        on_tool_call(step["name"], step["args"])
        usage.tool_calls += 1
        result = await mcp.call_tool(step["name"], step["args"])
        if result.is_error:
            continue
        if step["name"] == "search_knowledge":
            retrieved |= {p["source"] for p in result.structured_content["result"]}
        elif step["name"] == "propose_fix":
            proposal_ids.append(result.structured_content["id"])
    diagnosis = Diagnosis.model_validate(recording["diagnosis"])
    unverified = [s for s in diagnosis.sources if s not in retrieved]
    return Investigation(diagnosis, usage, unverified, proposal_ids)
