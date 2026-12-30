"""Run an evaluation scenario through the local Claude Code CLI instead of the paid API.

It uses the same prompt, tools and answer format as `agent.py`, but Claude Code runs the loop,
so its results are kept apart from the API ones. It relies on the user's own Claude Code login
and is meant for local evaluation only.
"""

import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path

from pydantic import ValidationError

from netops.agent import SYSTEM_PROMPT, AgentError, Diagnosis, Investigation, Usage
from netops.proposals import ProposalStore
from netops.scenarios import Scenario

TIMEOUT_SECONDS = 300
PREFIX = "mcp__netops__"


def command(case: Scenario, store: ProposalStore, model: str) -> list[str]:
    server = {
        "command": sys.executable,
        "args": ["-m", "netops.scenario_server", case.id, str(store.path)],
    }
    return [
        "claude",
        "--print",
        f"Investigate alarm {case.alarm_id}.",
        "--model",
        model,
        "--effort",
        "medium",
        "--system-prompt",
        SYSTEM_PROMPT,
        "--json-schema",
        json.dumps(Diagnosis.model_json_schema()),
        # Only the network tools: no shell or files, so the answers cannot be looked up.
        "--tools",
        "",
        "--mcp-config",
        json.dumps({"mcpServers": {"netops": server}}),
        "--strict-mcp-config",
        "--allowedTools",
        "mcp__netops",
        "--setting-sources",
        "",
        "--no-session-persistence",
        "--output-format",
        "stream-json",
        "--verbose",
    ]


def read(
    lines: Iterable[str],
    store: ProposalStore,
    on_tool_call: Callable[[str, dict], None] = lambda name, args: None,
) -> Investigation:
    """Turn the event stream into the same result that the API agent returns."""
    usage = Usage()
    searches: set[str] = set()
    retrieved: set[str] = set()
    final: dict = {}
    for line in lines:
        event = json.loads(line)
        if event["type"] == "system" and event.get("subtype") == "init":
            if not any(tool.startswith(PREFIX) for tool in event["tools"]):
                raise AgentError("Claude Code started without the network tools")
        elif event["type"] in ("assistant", "user"):
            content = event["message"]["content"]
            for block in content if isinstance(content, list) else []:
                if block["type"] == "tool_use" and block["name"].startswith(PREFIX):
                    usage.tool_calls += 1
                    on_tool_call(block["name"].removeprefix(PREFIX), block["input"])
                    if block["name"] == f"{PREFIX}search_knowledge":
                        searches.add(block["id"])
                elif block["type"] == "tool_result" and block["tool_use_id"] in searches:
                    retrieved |= sources(block["content"])
        elif event["type"] == "result":
            final = event
    if not final or final.get("is_error") or "structured_output" not in final:
        raise AgentError(f"Claude Code gave no diagnosis: {final.get('result', 'no result')}")
    try:
        diagnosis = Diagnosis.model_validate(final["structured_output"])
    except ValidationError as error:
        raise AgentError(f"Invalid diagnosis: {error}") from error
    usage.requests = final.get("num_turns", 0)
    unverified = [s for s in diagnosis.sources if s not in retrieved]
    return Investigation(diagnosis, usage, unverified, [p.id for p in store.list()])


def sources(content: str | list[dict]) -> set[str]:
    """Source ids in a search result, which is JSON inside one or more text blocks."""
    texts = [content] if isinstance(content, str) else [b.get("text", "") for b in content]
    found: set[str] = set()

    def walk(value) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("source"), str):
                found.add(value["source"])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    decoder = json.JSONDecoder()
    for text in texts:
        while text := text.lstrip():
            try:
                value, end = decoder.raw_decode(text)
            except json.JSONDecodeError:
                break
            walk(value)
            text = text[end:]
    return found


async def investigate(
    case: Scenario,
    store: ProposalStore,
    model: str,
    on_tool_call: Callable[[str, dict], None] = lambda name, args: None,
) -> Investigation:
    # Without the key, Claude Code uses its own login and never bills the API account.
    env = {k: v for k, v in os.environ.items() if not k.startswith(("ANTHROPIC_", "CLAUDE"))}
    with tempfile.TemporaryDirectory() as folder:
        process = await asyncio.create_subprocess_exec(
            *command(case, store, model),
            cwd=Path(folder),
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                out, err = await process.communicate()
        except TimeoutError:
            raise AgentError(f"No diagnosis after {TIMEOUT_SECONDS} seconds") from None
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
    if not out:
        raise AgentError(f"Claude Code failed: {err.decode(errors='replace')[-300:]}")
    return read(out.decode().splitlines(), store, on_tool_call)
