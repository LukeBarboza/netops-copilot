"""The worker and the dashboard, without Kafka or Claude."""

import pytest
from mcp import Client
from starlette.testclient import TestClient

from netops.agent import AgentError
from netops.dashboard import build_app
from netops.investigations import InvestigationStore, State
from netops.pipeline import handle
from netops.proposals import ProposalStore
from netops.recorded import replay
from netops.retrieval import KnowledgeBase
from netops.server import build_server
from netops.simulator import DEFAULT_WORLD, GROUND_TRUTH, Alarm

ALARM = DEFAULT_WORLD.alarms[1]
VALUE = ALARM.model_dump_json().encode()
ORIGIN = {"origin": "http://localhost"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def proposals(tmp_path):
    return ProposalStore(tmp_path / "state.db")


@pytest.fixture
def store(proposals):
    return InvestigationStore(proposals.path)


@pytest.fixture
def web(proposals, store):
    return TestClient(build_app(proposals, store), base_url="http://localhost")


@pytest.fixture
def agent(proposals):
    async def run(alarm, on_tool_call):
        run.calls += 1
        async with Client(build_server(proposals, KnowledgeBase())) as mcp:
            return await replay(alarm.id, mcp, on_tool_call=on_tool_call, pause=0)

    run.calls = 0
    return run


@pytest.mark.anyio
async def test_recordings_give_the_right_cause_and_cite_what_the_live_search_returns(proposals):
    async with Client(build_server(proposals, KnowledgeBase())) as mcp:
        for number, (alarm_id, cause) in enumerate(GROUND_TRUTH.items(), 1):
            result = await replay(alarm_id, mcp, pause=0)
            assert result.diagnosis.root_cause == cause
            assert result.unverified_sources == []
            # The recorded text mentions its proposal by number.
            assert result.proposal_ids == [number]
            assert f"proposal {number}" in result.diagnosis.recommended_action.lower()


@pytest.mark.anyio
async def test_a_repeated_alarm_is_investigated_once(store, agent):
    assert await handle(VALUE, store, agent, "recorded")
    assert await handle(VALUE, store, agent, "recorded")
    [record] = store.list()
    assert agent.calls == 1
    assert record.state is State.DONE and record.steps[-1].name == "propose_fix"


@pytest.mark.anyio
async def test_an_alarm_cut_short_by_a_crash_starts_again(store, agent, proposals):
    store.start(ALARM, "recorded")
    store.add_step(ALARM.id, "ping_device", {"device_id": "left-over"})
    assert await handle(VALUE, store, agent, "recorded")
    [record] = store.list()
    assert record.state is State.DONE
    assert "left-over" not in str(record.steps)
    assert len(proposals.list()) == 1


@pytest.mark.anyio
async def test_a_failed_investigation_is_stored(store):
    async def broken(alarm, on_tool_call):
        raise AgentError("stopped early")

    assert await handle(VALUE, store, broken, "api")
    [record] = store.list()
    assert (record.state, record.error) == (State.FAILED, "stopped early")


@pytest.mark.anyio
@pytest.mark.parametrize("value", [b"", b"not json", b'{"id": "ALM-1"}'])
async def test_a_message_that_is_not_an_alarm_is_refused(store, agent, value):
    assert not await handle(value, store, agent, "recorded")
    assert store.list() == [] and agent.calls == 0


@pytest.mark.anyio
async def test_approving_on_the_dashboard_clears_the_alarm(store, agent, web):
    await handle(VALUE, store, agent, "recorded")
    [alarm] = web.get("/api/state").json()["alarms"]
    assert alarm["active"] and alarm["proposals"][0]["status"] == "pending"

    url = f"/api/proposals/{alarm['proposals'][0]['id']}/decision"
    answer = web.post(url, json={"decision": "approve"}, headers=ORIGIN)
    assert answer.json()["outcome"] == "resolved"
    [alarm] = web.get("/api/state").json()["alarms"]
    assert not alarm["active"]
    assert web.post(url, json={"decision": "reject"}, headers=ORIGIN).status_code == 409


@pytest.mark.anyio
async def test_other_sites_cannot_decide(store, agent, web, proposals):
    await handle(VALUE, store, agent, "recorded")
    url, body = "/api/proposals/1/decision", {"decision": "approve"}
    assert web.post(url, json=body).status_code == 403
    assert web.post(url, json=body, headers={"origin": "https://evil.example"}).status_code == 403
    rebound = {"host": "evil.example", "origin": "http://evil.example"}
    assert web.post(url, json=body, headers=rebound).status_code == 400
    assert proposals.list()[0].status == "pending"


@pytest.mark.parametrize("body", [b"", b"[]", b'{"decision": "maybe"}', b"\xff"])
def test_a_malformed_decision_is_refused(web, body):
    assert web.post("/api/proposals/1/decision", content=body, headers=ORIGIN).status_code == 400


def test_the_dashboard_only_shows_alarms_that_arrived(web, store):
    assert web.get("/api/state").json()["alarms"] == []
    store.start(Alarm.model_validate_json(VALUE), "recorded")
    [alarm] = web.get("/api/state").json()["alarms"]
    assert alarm["state"] == "running" and "GROUND_TRUTH" not in web.get("/").text
