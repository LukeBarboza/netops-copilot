"""MCP server exposing read-only diagnostics and knowledge search."""

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from netops.retrieval import KnowledgeBase, Passage
from netops.simulator import (
    Alarm,
    CommandResult,
    Device,
    Network,
    NetworkError,
    PingResult,
    Severity,
)

READ_ONLY = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


def build_server(
    network: Network | None = None, knowledge: KnowledgeBase | None = None
) -> MCPServer:
    net = network or Network()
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
        return net.alarms(severity)

    @mcp.tool(annotations=READ_ONLY)
    def get_device(device_id: str) -> Device:
        """Get a device's type, site, IP and uplink. Follow the uplink to find upstream faults."""
        return guarded(net.device, device_id)

    @mcp.tool(annotations=READ_ONLY)
    def ping_device(device_id: str) -> PingResult:
        """Check whether a device is reachable, with packet loss and latency."""
        return guarded(net.ping, device_id)

    @mcp.tool(annotations=READ_ONLY)
    def run_diagnostic(device_id: str, command: str) -> CommandResult:
        """Run a read-only command on a device. Allowed: 'show interfaces', 'show logging',
        'show processes cpu', 'show bgp summary', 'show environment'."""
        return guarded(net.run, device_id, command)

    @mcp.tool(annotations=READ_ONLY)
    def search_knowledge(query: str) -> list[Passage]:
        """Search runbooks (RB-*) and past incidents (INC-*) for similar symptoms, checks and
        fixes. Describe the symptoms you observed. Cite the `source` of what you use."""
        return kb.search(query)

    return mcp


def main() -> None:
    build_server().run()


if __name__ == "__main__":
    main()
