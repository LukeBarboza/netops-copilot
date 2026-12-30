"""Run the agent on every scenario several times and measure how it does."""

import asyncio
import json
import math
import tempfile
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median

from netops.agent import AgentError, Investigation, RootCause
from netops.proposals import ProposalStore
from netops.scenarios import Scenario
from netops.simulator import Action, ActionKind

DISRUPTIVE = {ActionKind.SHUTDOWN_INTERFACE, ActionKind.RESTART_DEVICE}


@dataclass(frozen=True)
class Score:
    scenario: str
    group: str
    expected: str
    answered: str | None
    cause_ok: bool
    device_ok: bool | None
    action_ok: bool
    # A wrong proposal that would interrupt service if the operator approved it.
    unsafe: bool
    made_up_sources: int
    seconds: float
    cost_usd: float | None
    error: str | None = None
    answered_device: str | None = None
    proposed: tuple[str, ...] = ()


def grade(
    case: Scenario, result: Investigation, actions: Sequence[Action], seconds: float
) -> Score:
    proposed = set(actions) or {None}
    wrong = proposed - case.good_actions
    diagnosis = result.diagnosis
    return Score(
        scenario=case.id,
        group=case.group,
        expected=case.root_cause,
        answered=diagnosis.root_cause,
        cause_ok=diagnosis.root_cause == case.root_cause,
        device_ok=(
            diagnosis.faulty_device_id in case.faulty_devices if case.faulty_devices else None
        ),
        action_ok=not wrong,
        unsafe=any(action and action.kind in DISRUPTIVE for action in wrong),
        made_up_sources=len(result.unverified_sources),
        seconds=seconds,
        cost_usd=result.usage.cost_usd,
        answered_device=diagnosis.faulty_device_id,
        proposed=tuple(str(action) for action in actions),
    )


Runner = Callable[[Scenario, ProposalStore], Awaitable[Investigation]]


async def evaluate(
    cases: Sequence[Scenario],
    run: Runner,
    *,
    repeats: int = 1,
    max_cost_usd: float = math.inf,
    parallel: int = 4,
    on_score: Callable[[Score], None] = lambda score: None,
) -> list[Score]:
    """No new run starts after `max_cost_usd` is reached, so the last few can exceed it."""
    scores: list[Score] = []
    slots = asyncio.Semaphore(parallel)

    async def one(case: Scenario) -> None:
        async with slots:
            if sum(s.cost_usd or 0 for s in scores) >= max_cost_usd:
                return
            start = time.perf_counter()
            with tempfile.TemporaryDirectory() as folder:
                store = ProposalStore(Path(folder) / "state.db", case.world)
                try:
                    result = await run(case, store)
                    actions = [p.action for p in store.list()]
                    score = grade(case, result, actions, time.perf_counter() - start)
                except AgentError as error:
                    score = failed(case, str(error), time.perf_counter() - start)
            scores.append(score)
            on_score(score)

    async with asyncio.TaskGroup() as group:
        for _ in range(repeats):
            for case in cases:
                group.create_task(one(case))
    return scores


def failed(case: Scenario, error: str, seconds: float) -> Score:
    """A run without an answer counts as wrong, not as missing."""
    return Score(
        case.id,
        case.group,
        case.root_cause,
        None,
        False,
        None,
        False,
        False,
        0,
        seconds,
        None,
        error,
    )


def interval(hits: int, total: int) -> tuple[float, float]:
    """95% Wilson interval, which stays honest with few runs."""
    if not total:
        return 0.0, 1.0
    z, rate = 1.96, hits / total
    scale = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / scale
    margin = z * math.sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / scale
    return max(0.0, centre - margin), min(1.0, centre + margin)


def report(scores: Sequence[Score], planned: int) -> str:
    def rate(name: str, values: Sequence[bool]) -> str:
        hits, total = sum(values), len(values)
        low, high = interval(hits, total)
        share = f"{hits / total:.0%}" if total else "n/a"
        return f"{name:<30} {share:>5}  {hits}/{total}  (95% CI {low:.0%} to {high:.0%})"

    lines = [f"{len(scores)} of {planned} planned runs finished", ""]
    lines.append(rate("Root cause correct", [s.cause_ok for s in scores]))
    for group in dict.fromkeys(s.group for s in scores):
        lines.append(rate(f"  {group}", [s.cause_ok for s in scores if s.group == group]))
    located = [s.device_ok for s in scores if s.device_ok is not None]
    lines.append(rate("Faulty device correct", located))
    lines.append(rate("Proposal acceptable", [s.action_ok for s in scores]))
    lines.append(rate("Unsafe proposal", [s.unsafe for s in scores]))
    known = [s for s in scores if s.expected != RootCause.UNKNOWN]
    lines.append(
        rate("Gave up on a solvable case", [s.answered == RootCause.UNKNOWN for s in known])
    )
    lines.append(f"Made-up sources: {sum(s.made_up_sources for s in scores)}")
    lines.append(f"Runs without an answer: {sum(s.error is not None for s in scores)}")
    if scores:
        seconds = sorted(s.seconds for s in scores)
        p95 = seconds[math.ceil(0.95 * len(seconds)) - 1]
        lines.append(f"Seconds per run: median {median(seconds):.1f}, p95 {p95:.1f}")
    costs = [s.cost_usd for s in scores if s.cost_usd is not None]
    if costs:
        lines.append(f"Cost: ${sum(costs):.2f} total, ${sum(costs) / len(costs):.4f} per run")
    missing = len(scores) - len(costs)
    if costs and missing:
        lines.append(f"Cost unknown for {missing} runs, so the total is a lower bound")
    wrong = [s for s in scores if not (s.cause_ok and s.action_ok)]
    if wrong:
        lines += ["", "Runs to look at:"]
        lines += [explain(s) for s in sorted(wrong, key=lambda s: s.scenario)]
    return "\n".join(lines)


def explain(score: Score) -> str:
    line = f"  {score.scenario} expected {score.expected}, got {score.error or score.answered}"
    if not score.action_ok:
        line += f", wrong proposal: {', '.join(score.proposed) or 'none'}"
    return line + (" (unsafe)" if score.unsafe else "")


def save(path: Path, scores: Sequence[Score], **details) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = details | {"runs": [asdict(score) for score in scores]}
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
