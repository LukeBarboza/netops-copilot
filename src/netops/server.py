"""MCP server: read-only diagnostics, knowledge search and fix proposals.

There is no approval tool on purpose. Approving is a separate command for a person.
"""

import os
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from netops.proposals import Proposal, ProposalStore
from netops.retrieval import KnowledgeBase, Passage
from netops.simulator import (
    Action,
    ActionKind,
    Alarm,
    CommandResult,
    Device,
    NetworkError,
    PingResult,
    Severity,
)

READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


# Not destructive: a proposal only adds a pending record.
PROPOSE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)


def default_store() -> ProposalStore:
    default = Path.home() / ".netops-copilot" / "state.db"
    return ProposalStore(Path(os.environ.get("NETOPS_DB", default)))


def build_server(
    store: ProposalStore | None = None, knowledge: KnowledgeBase | None = None
) -> MCPServer:
    store = store or default_store()
    kb = knowledge or KnowledgeBase()
    mcp = MCPServer("netops-copilot")

    def guarded(call, *args):
        try:
            return call(*args)
        except NetworkError as error:
            raise ToolError(str(error)) from error

    @mcp.tool(annotations=READ_ONLY)
    def list_alarms(severity: Severity | None = None) -> list[Alarm]:
        """List active network alarms, optionally filtered by severity."""
        return store.network().alarms(severity)

    @mcp.tool(annotations=READ_ONLY)
    def get_device(device_id: str) -> Device:
        """Get a device's type, site, IP and uplink. Follow the uplink to find upstream faults."""
        return guarded(store.network().device, device_id)

    @mcp.tool(annotations=READ_ONLY)
    def ping_device(device_id: str) -> PingResult:
        """Check whether a device is reachable, with packet loss and latency."""
        return guarded(store.network().ping, device_id)

    @mcp.tool(annotations=READ_ONLY)
    def run_diagnostic(device_id: str, command: str) -> CommandResult:
        """Run a read-only command on a device. Allowed: 'show interfaces', 'show logging',
        'show processes cpu', 'show bgp summary', 'show environment'."""
        return guarded(store.network().run, device_id, command)

    @mcp.tool(annotations=READ_ONLY)
    def search_knowledge(query: str) -> list[Passage]:
        """Search runbooks (RB-*) and past incidents (INC-*) for similar symptoms, checks and
        fixes. Describe the symptoms you observed. Cite the `source` of what you use."""
        return kb.search(query)

    @mcp.tool(annotations=PROPOSE)
    def propose_fix(
        alarm_id: str,
        action: ActionKind,
        device_id: str,
        reason: str,
        target: str | None = None,
    ) -> Proposal:
        """Propose one fix for a human operator to approve. Nothing runs until they do.
        send_technician covers any work on site: replacing parts, cabling, cleaning optics, power
        and cooling. The other actions are remote and need a reachable device. restart_device
        does not repair broken hardware.
        `target` is the interface for shutdown_interface (such as Gi0/1) or the neighbor device
        id for sync_bgp_password; leave it empty for restart_device and send_technician.
        In `reason`, give the evidence and the risk, so the operator can decide."""
        fix = Action(kind=action, device_id=device_id, target=target or None)
        return guarded(store.propose, alarm_id, fix, reason)

    @mcp.tool(annotations=READ_ONLY)
    def get_proposal(proposal_id: int) -> Proposal:
        """See whether the operator approved a proposal and what the check found afterwards."""
        return guarded(store.get, proposal_id)

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
