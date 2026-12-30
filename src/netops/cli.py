"""Diagnose alarms, then review the fixes that the agent proposes."""

import argparse
import asyncio
import getpass
import logging
import math
import os
import sys
from pathlib import Path

import anthropic
import uvicorn
from mcp import Client

from netops import claude_code, pipeline
from netops.agent import DEFAULT_MODEL, AgentError, Investigation, investigate
from netops.dashboard import build_app
from netops.evaluation import Score, evaluate, report, save
from netops.hard_scenarios import HARD_SCENARIOS
from netops.investigations import InvestigationStore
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


async def score(cases: list[Scenario], repeats: int, max_cost: float | None, output: Path) -> int:
    """Without `max_cost` the runs go through Claude Code, which has no price per run."""

    async def finish(run, budget: float, runner: str) -> int:
        scores = await evaluate(
            cases,
            run,
            repeats=repeats,
            max_cost_usd=budget,
            on_score=lambda s: print(f"  {s.scenario} {mark(s)}", flush=True),
        )
        print("\n" + report(scores, repeats * len(cases)))
        save(output, scores, model=chosen_model(), runner=runner, repeats=repeats)
        print(f"\nSaved to {output}")
        return 0

    if max_cost is None:

        async def run_local(case: Scenario, store: ProposalStore) -> Investigation:
            return await claude_code.investigate(case, store, chosen_model())

        return await finish(run_local, math.inf, "claude-code")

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

        return await finish(run, max_cost, "api")


def mark(score: Score) -> str:
    if score.error:
        return f"FAILED: {score.error}"
    return "ok" if score.cause_ok and score.action_ok else "WRONG"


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
    scoring = commands.add_parser("score", help="measure the agent on a set of scenarios")
    scoring.add_argument("--set", choices=["basic", "hard"], default="basic")
    scoring.add_argument("--repeats", type=int, default=3)
    how = scoring.add_mutually_exclusive_group(required=True)
    how.add_argument("--max-cost", type=float, help="use the paid API, stop near this many USD")
    how.add_argument("--claude-code", action="store_true", help="use your Claude Code login")
    scoring.add_argument("--output", type=Path, help="default: evals/results/<set>.json")
    commands.add_parser("proposals", help="list proposed fixes and what happened to them")
    commands.add_parser("review", help="approve or reject a fix").add_argument("id", type=int)
    feeding = commands.add_parser("feed", help="publish the demo alarms to Kafka")
    feeding.add_argument("--interval", type=float, default=6, help="seconds between alarms")
    working = commands.add_parser("worker", help="investigate alarms as they arrive from Kafka")
    working.add_argument(
        "--agent",
        choices=["recorded", "api"],
        default=os.environ.get("NETOPS_AGENT", "recorded"),
        help="replay recorded decisions, or call the paid API",
    )
    serving = commands.add_parser("dashboard", help="open the local dashboard server")
    serving.add_argument("--host", default="127.0.0.1")
    serving.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    kafka = os.environ.get("KAFKA_SERVERS", "localhost:9092")
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s")
    logging.getLogger("netops").setLevel(logging.INFO)

    try:
        match args.command:
            case "diagnose":
                code = asyncio.run(diagnose(args.alarm_id, default_store()))
            case "score":
                cases = HARD_SCENARIOS if args.set == "hard" else SCENARIOS
                output = args.output or Path(f"evals/results/{args.set}.json")
                code = asyncio.run(score(cases, args.repeats, args.max_cost, output))
            case "feed":
                code = asyncio.run(pipeline.feed(kafka, args.interval))
            case "worker":
                code = asyncio.run(
                    pipeline.work(kafka, default_store(), args.agent, chosen_model())
                )
            case "dashboard":
                store = default_store()
                app = build_app(store, InvestigationStore(store.path))
                code = uvicorn.run(app, host=args.host, port=args.port, access_log=False)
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
