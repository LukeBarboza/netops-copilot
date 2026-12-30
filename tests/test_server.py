import json
import re
import sys

import pytest
from mcp import Client, ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from netops.proposals import ProposalStore
from netops.server import build_server
from netops.simulator import ALLOWED_COMMANDS, GROUND_TRUTH, Network

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(tmp_path):
    async with Client(build_server(ProposalStore(tmp_path / "state.db"))) as session:
        yield session


async def test_the_agent_can_only_observe_and_propose(client):
    tools = {t.name: t for t in (await client.list_tools()).tools}
    writes = {name for name, t in tools.items() if not t.annotations.read_only_hint}
    assert writes == {"propose_fix"}
    assert not [name for name in tools if re.search("approve|reject|execute|apply", name)]


async def test_a_proposal_through_mcp_stays_pending(client):
    fix = {"action": "shutdown_interface", "device_id": "sw-dist-02", "target": "Gi0/7"}
    args = {"alarm_id": "ALM-1002", "reason": "loop", **fix}
    created = await client.call_tool("propose_fix", args)
    seen = await client.call_tool("get_proposal", {"proposal_id": 1})
    assert created.structured_content == seen.structured_content
    assert seen.structured_content["status"] == "pending"
    alarms = (await client.call_tool("list_alarms", {})).structured_content["result"]
    assert "ALM-1002" in {a["id"] for a in alarms}


async def test_filters_alarms_by_severity(client):
    result = await client.call_tool("list_alarms", {"severity": "critical"})
    alarms = result.structured_content["result"]
    assert {a["id"] for a in alarms} == {"ALM-1001", "ALM-1004"}


@pytest.mark.parametrize("command", ["reload", "configure terminal", "show logging; reload"])
async def test_refuses_commands_outside_the_allow_list(client, command):
    result = await client.call_tool(
        "run_diagnostic", {"device_id": "rtr-core-01", "command": command}
    )
    assert result.is_error
    assert "Command refused" in result.content[0].text


async def test_unknown_device_is_a_clear_error(client):
    result = await client.call_tool("ping_device", {"device_id": "nope"})
    assert result.is_error
    assert "Unknown device" in result.content[0].text


async def test_power_outage_is_found_by_following_the_uplink(client):
    ping = await client.call_tool("ping_device", {"device_id": "enb-lte-07"})
    assert ping.structured_content["reachable"] is False
    blocked = await client.call_tool(
        "run_diagnostic", {"device_id": "enb-lte-07", "command": "show logging"}
    )
    assert blocked.is_error

    device = await client.call_tool("get_device", {"device_id": "enb-lte-07"})
    uplink = device.structured_content["uplink"]
    result = await client.call_tool(
        "run_diagnostic", {"device_id": uplink, "command": "show environment"}
    )
    assert "ON BATTERY" in result.structured_content["output"]


async def test_root_causes_never_leak_through_tools(client):
    network = Network()
    seen = [str((await client.list_tools()).tools)]
    seen.append(str(await client.call_tool("list_alarms", {})))
    for device_id in network._devices:
        seen.append(str(await client.call_tool("get_device", {"device_id": device_id})))
        for command in ALLOWED_COMMANDS:
            args = {"device_id": device_id, "command": command}
            seen.append(str(await client.call_tool("run_diagnostic", args)))
    text = json.dumps(seen)
    assert not [cause for cause in GROUND_TRUTH.values() if cause in text]


def test_every_alarm_has_a_known_device_and_root_cause():
    network = Network()
    for alarm in network.alarms():
        assert network.device(alarm.device_id)
        assert alarm.id in GROUND_TRUTH


async def test_works_over_stdio_as_a_real_process(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "netops.server"],
        env={"NETOPS_DB": str(tmp_path / "s.db")},
    )
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        result = await session.call_tool("ping_device", {"device_id": "rtr-core-01"})
        assert result.structured_content["reachable"] is True
