"""Agent loop tests with a scripted Claude: no network, no cost."""

import json
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest
from mcp import Client

from netops import cli
from netops.agent import MAX_STEPS, AgentError, RootCause, investigate
from netops.retrieval import KnowledgeBase
from netops.server import build_server, default_store
from netops.simulator import GROUND_TRUTH

pytestmark = pytest.mark.anyio

ANSWER = {
    "root_cause": "site_power_outage",
    "faulty_device_id": "rtr-site-07",
    "explanation": "The site lost mains power.",
    "evidence": ["Power: ON BATTERY"],
    "recommended_action": "Restore power.",
    "sources": [],
    "needs_site_visit": True,
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


def reply(stop_reason, *content, model="claude-opus-5-6"):
    usage = NS(
        input_tokens=1000,
        output_tokens=100,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=None,
    )
    return NS(stop_reason=stop_reason, content=list(content), usage=usage, model=model)


def tool(id, name, **args):
    return NS(type="tool_use", id=id, name=name, input=args)


def answer(**changes):
    return NS(type="text", text=json.dumps(ANSWER | changes))


@pytest.fixture(autouse=True)
def private_state(tmp_path, monkeypatch):
    monkeypatch.setenv("NETOPS_DB", str(tmp_path / "state.db"))


def keyword_only_kb():
    kb = KnowledgeBase()
    search = kb.search
    kb.search = lambda query: search(query, mode="keyword")
    return kb


class FakeClaude:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    async def _create(self, **request):
        self.requests.append(request | {"messages": list(request["messages"])})
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


async def run(claude):
    async with Client(build_server(knowledge=keyword_only_kb())) as mcp:
        return await investigate("ALM-1004", claude, mcp)


async def run_expecting_error(claude, match):
    # Checked inside the session, which wraps exceptions that cross it in a group.
    async with Client(build_server(knowledge=keyword_only_kb())) as mcp:
        with pytest.raises(AgentError, match=match):
            await investigate("ALM-1004", claude, mcp)


async def test_runs_parallel_tools_and_returns_all_results_in_one_message():
    claude = FakeClaude(
        reply(
            "tool_use",
            tool("a", "ping_device", device_id="enb-lte-07"),
            tool("b", "run_diagnostic", device_id="enb-lte-07", command="show logging"),
        ),
        reply("end_turn", answer()),
    )
    result = await run(claude)

    results = claude.requests[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"]
    assert [r["is_error"] for r in results] == [False, True]
    assert "unreachable" in results[1]["content"]
    assert result.diagnosis.root_cause is RootCause.SITE_POWER_OUTAGE
    assert (result.usage.requests, result.usage.tool_calls) == (2, 2)
    assert result.usage.cost_usd == pytest.approx((2000 * 4 + 200 * 20) / 1_000_000)


async def test_flags_cited_sources_that_were_never_retrieved():
    claude = FakeClaude(
        reply("tool_use", tool("a", "search_knowledge", query="mains power battery site")),
        reply("end_turn", answer(sources=["RB-07", "RB-99"])),
    )
    assert (await run(claude)).unverified_sources == ["RB-99"]


async def test_reports_the_proposals_it_made():
    fix = {"action": "send_technician", "device_id": "rtr-site-07", "reason": "no mains power"}
    claude = FakeClaude(
        reply("tool_use", tool("a", "propose_fix", alarm_id="ALM-1004", **fix)),
        reply("end_turn", answer()),
    )
    assert (await run(claude)).proposal_ids == [1]


@pytest.mark.parametrize("stop", ["max_tokens", "refusal", "schema_enforcement_failed"])
async def test_never_runs_tools_from_an_interrupted_response(stop):
    claude = FakeClaude(reply(stop, tool("a", "ping_device", device_id="rtr-core-01")))
    await run_expecting_error(claude, stop)
    assert len(claude.requests) == 1


async def test_stops_after_the_step_limit():
    claude = FakeClaude(reply("tool_use", tool("a", "list_alarms")))
    await run_expecting_error(claude, "No diagnosis")
    assert len(claude.requests) == MAX_STEPS


async def test_cost_is_unknown_when_another_model_answers():
    result = await run(FakeClaude(reply("end_turn", answer(), model="other-model")))
    assert result.usage.cost_usd is None


def test_every_ground_truth_is_a_known_root_cause():
    assert set(GROUND_TRUTH.values()) <= set(RootCause)


async def test_cli_explains_api_errors_without_a_traceback(monkeypatch, capsys):
    async def rejected(*args, **kwargs):
        request = httpx2.Request("POST", "https://example.test")
        response = httpx2.Response(401, request=request)
        raise anthropic.AuthenticationError("bad key", response=response, body=None)

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(cli, "investigate", rejected)
    assert await cli.diagnose("ALM-1001", default_store()) == 2
    assert "Check ANTHROPIC_API_KEY" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "function"),
    [
        (["diagnose", "ALM-1001"], "diagnose"),
        (["score", "--max-cost", "1"], "score"),
        (["score", "--claude-code", "--set", "hard"], "score"),
    ],
)
def test_commands_reach_their_function(monkeypatch, argv, function):
    async def finished(*args):
        return 7

    monkeypatch.setattr(cli, function, finished)
    monkeypatch.setattr("sys.argv", ["netops", *argv])
    with pytest.raises(SystemExit) as stop:
        cli.main()
    assert stop.value.code == 7
