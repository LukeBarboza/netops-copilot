"""Diagnose alarms, then review the fixes that the agent proposes."""

import argparse
import asyncio
import getpass
import os
import sys
import tempfile
from pathlib import Path

import anthropic
from mcp import Client

from netops.agent import DEFAULT_MODEL, AgentError, Investigation, investigate
from netops.proposals import Proposal, ProposalStore
from netops.server import build_server, default_store
from netops.simulator import GROUND_TRUTH, NetworkError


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
    for proposal_id in result.proposal_ids:
        print(f"  Waiting for approval: netops review {proposal_id}")


def explain(error: anthropic.AnthropicError) -> str:
    if isinstance(error, anthropic.AuthenticationError):
        return "Claude rejected the credentials. Check ANTHROPIC_API_KEY."
    if isinstance(error, anthropic.APIStatusError):
        return f"Claude API error {error.status_code}: {error.message}"
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach the Claude API."
    return f"Claude client error: {error}"


async def run(alarm_ids: list[str], store: ProposalStore, score: bool) -> int:
    model = os.environ.get("NETOPS_MODEL", DEFAULT_MODEL)
    correct = 0
    async with anthropic.AsyncAnthropic() as claude, Client(build_server(store)) as mcp:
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
    return 0


def summary(p: Proposal) -> str:
    line = f"#{p.id} {p.alarm_id} [{p.status}] {p.action}"
    if p.decided_by:
        line += f" | {p.decided_by}, {p.decided_at:%Y-%m-%d %H:%M} UTC"
    return line + (f" | {p.outcome}" if p.outcome else "")


def printable(text: str) -> str:
    """The model writes the reason, so it must not be able to redraw the approval screen."""
    return "".join(char if char.isprintable() else " " for char in text)


def review(store: ProposalStore, proposal_id: int) -> int:
    proposal = store.get(proposal_id)
    print(f"{summary(proposal)}\n  Reason: {printable(proposal.reason)}")
    if not sys.stdin.isatty():
        # Keeps scripts and agents with shell access from approving by accident.
        print("Refused: a person must review this in an interactive terminal.", file=sys.stderr)
        return 2
    answer = input(f"Type 'approve {proposal_id}' to run it, 'reject' to refuse: ").strip()
    if answer == f"approve {proposal_id}":
        print(summary(store.approve(proposal_id, getpass.getuser())))
    elif answer == "reject":
        print(summary(store.reject(proposal_id, getpass.getuser())))
    else:
        print("Nothing changed.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="netops", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    diagnose = commands.add_parser("diagnose", help="investigate one alarm with Claude (paid API)")
    diagnose.add_argument("alarm_id", choices=sorted(GROUND_TRUTH))
    commands.add_parser("score", help="investigate every scenario and score it (paid API)")
    commands.add_parser("proposals", help="list proposed fixes and what happened to them")
    commands.add_parser("review", help="approve or reject a fix").add_argument("id", type=int)
    args = parser.parse_args()

    try:
        match args.command:
            case "diagnose":
                code = asyncio.run(run([args.alarm_id], default_store(), score=False))
            case "score":
                with tempfile.TemporaryDirectory() as folder:
                    store = ProposalStore(Path(folder) / "state.db")
                    code = asyncio.run(run(sorted(GROUND_TRUTH), store, score=True))
            case "proposals":
                lines = [summary(p) for p in default_store().list()]
                print("\n".join(lines) or "No proposals yet.")
                code = 0
            case "review":
                code = review(default_store(), args.id)
    except NetworkError as error:
        sys.exit(str(error))
    sys.exit(code)


if __name__ == "__main__":
    main()
