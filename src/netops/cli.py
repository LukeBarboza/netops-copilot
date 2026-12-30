"""Diagnose alarms, then review the fixes that the agent proposes."""

import argparse
import asyncio
import getpass
import os
import sys
from pathlib import Path

import anthropic
from mcp import Client

from netops.agent import DEFAULT_MODEL, AgentError, Investigation, investigate
from netops.evaluation import evaluate, report, save
from netops.proposals import Proposal, ProposalStore
from netops.retrieval import KnowledgeBase
from netops.scenarios import SCENARIOS, Scenario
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


def chosen_model() -> str:
    return os.environ.get("NETOPS_MODEL", DEFAULT_MODEL)


async def diagnose(alarm_id: str, store: ProposalStore) -> int:
    async with anthropic.AsyncAnthropic() as claude, Client(build_server(store)) as mcp:
        # Handled inside, because the MCP session wraps whatever crosses it in a group.
        try:
            result = await investigate(
                alarm_id,
                claude,
                mcp,
                model=chosen_model(),
                on_tool_call=lambda name, args: print(f"  > {name} {args}"),
            )
        except AgentError as error:
            print(f"\n{alarm_id}: failed. {error}", file=sys.stderr)
            return 1
        except anthropic.AnthropicError as error:
            print(explain(error), file=sys.stderr)
            return 2
    show(alarm_id, result)
    return 0


async def score(repeats: int, max_cost: float, output: Path) -> int:
    knowledge = KnowledgeBase()
    knowledge.search("warm up")  # Keeps model loading out of the first run's time.

    async with anthropic.AsyncAnthropic() as claude:

        async def run(case: Scenario, store: ProposalStore) -> Investigation:
            async with Client(build_server(store, knowledge)) as mcp:
                try:
                    return await investigate(case.alarm_id, claude, mcp, model=chosen_model())
                except (AgentError, anthropic.AnthropicError) as error:
                    failure = error
            if isinstance(failure, anthropic.AnthropicError):
                failure = AgentError(explain(failure))
            raise failure

        scores = await evaluate(
            SCENARIOS,
            run,
            repeats=repeats,
            max_cost_usd=max_cost,
            on_score=lambda s: print(f"  {s.scenario} {'ok' if s.cause_ok else 'WRONG'}"),
        )
    print("\n" + report(scores, repeats * len(SCENARIOS)))
    save(output, scores, model=chosen_model(), repeats=repeats)
    print(f"\nSaved to {output}")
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
    diagnosing = commands.add_parser(
        "diagnose", help="investigate one alarm with Claude (paid API)"
    )
    diagnosing.add_argument("alarm_id", choices=sorted(GROUND_TRUTH))
    scoring = commands.add_parser("score", help="measure the agent on every scenario (paid API)")
    scoring.add_argument("--repeats", type=int, default=3)
    scoring.add_argument("--max-cost", type=float, required=True, help="stop near this many USD")
    scoring.add_argument("--output", type=Path, default=Path("evals/results/latest.json"))
    commands.add_parser("proposals", help="list proposed fixes and what happened to them")
    commands.add_parser("review", help="approve or reject a fix").add_argument("id", type=int)
    args = parser.parse_args()

    try:
        match args.command:
            case "diagnose":
                code = asyncio.run(diagnose(args.alarm_id, default_store()))
            case "score":
                code = asyncio.run(score(args.repeats, args.max_cost, args.output))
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
