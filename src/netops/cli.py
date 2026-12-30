"""Command line: `netops ALM-1001` diagnoses one alarm, `netops --all` scores every scenario."""

import argparse
import asyncio
import os
import sys

import anthropic
from mcp import Client

from netops.agent import DEFAULT_MODEL, AgentError, Investigation, investigate
from netops.server import build_server
from netops.simulator import GROUND_TRUTH


def show(alarm_id: str, result: Investigation) -> None:
    d, u = result.diagnosis, result.usage
    cost = "unknown" if u.cost_usd is None else f"${u.cost_usd:.4f}"
    print(f"\n{alarm_id}: {d.root_cause} on {d.faulty_device_id}")
    print(f"  {d.explanation}")
    for item in d.evidence:
        print(f"  - {item}")
    print(f"  Action: {d.recommended_action}")
    print(f"  Sources: {', '.join(d.sources) or 'none'}")
    if result.unverified_sources:
        print(f"  WARNING, cited but never retrieved: {', '.join(result.unverified_sources)}")
    print(f"  Site visit needed: {'yes' if d.needs_site_visit else 'no'}")
    print(f"  {u.tool_calls} tool calls, {u.requests} requests, cost {cost}")


def explain(error: anthropic.AnthropicError) -> str:
    if isinstance(error, anthropic.AuthenticationError):
        return "Claude rejected the credentials. Check ANTHROPIC_API_KEY."
    if isinstance(error, anthropic.APIStatusError):
        return f"Claude API error {error.status_code}: {error.message}"
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach the Claude API."
    return f"Claude client error: {error}"


async def run(alarm_ids: list[str], score: bool) -> int:
    model = os.environ.get("NETOPS_MODEL", DEFAULT_MODEL)
    correct = 0
    async with anthropic.AsyncAnthropic() as claude, Client(build_server()) as mcp:
        for alarm_id in alarm_ids:
            try:
                result = await investigate(
                    alarm_id,
                    claude,
                    mcp,
                    model=model,
                    on_tool_call=lambda name, args: print(f"  > {name} {args}"),
                )
            except AgentError as error:
                print(f"\n{alarm_id}: failed. {error}", file=sys.stderr)
                continue
            except anthropic.AnthropicError as error:
                # Handled here because the MCP session wraps whatever crosses it in a group.
                print(explain(error), file=sys.stderr)
                return 2
            show(alarm_id, result)
            correct += result.diagnosis.root_cause == GROUND_TRUTH[alarm_id]
    if score:
        print(f"\nRoot cause correct: {correct}/{len(alarm_ids)}")
    return 0 if correct == len(alarm_ids) else 1


def main() -> None:
    parser = argparse.ArgumentParser(prog="netops", description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("alarm_id", nargs="?", choices=sorted(GROUND_TRUTH))
    group.add_argument("--all", action="store_true", help="run and score every scenario")
    args = parser.parse_args()
    alarm_ids = sorted(GROUND_TRUTH) if args.all else [args.alarm_id]
    sys.exit(asyncio.run(run(alarm_ids, score=args.all)))


if __name__ == "__main__":
    main()
