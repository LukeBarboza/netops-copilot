"""A small simulated telecom network. All devices, sites and faults are fictional.

Each fault scenario has a hidden root cause (`GROUND_TRUTH`). It exists only to score
the agent later and must never be reachable through the MCP tools.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel


class Severity(StrEnum):
    CRITICAL = "critical"
    MAJOR = "major"
    MINOR = "minor"


class Alarm(BaseModel):
    id: str
    device_id: str
    severity: Severity
    message: str


class Device(BaseModel):
    id: str
    kind: str
    site: str
    ip: str
    uplink: str | None


class PingResult(BaseModel):
    device_id: str
    reachable: bool
    packet_loss_pct: int
    avg_latency_ms: float | None


class CommandResult(BaseModel):
    device_id: str
    command: str
    output: str


class NetworkError(Exception):
    """An expected failure, safe to show to the agent."""


@dataclass(frozen=True)
class SimulatedDevice:
    info: Device
    loss_pct: int = 0
    latency_ms: float = 4.0
    outputs: dict[str, str] = field(default_factory=dict)


# Read-only diagnostics. Anything outside this list is refused.
ALLOWED_COMMANDS = (
    "show interfaces",
    "show logging",
    "show processes cpu",
    "show bgp summary",
    "show environment",
)

_HEALTHY = {
    "show interfaces": "All interfaces up/up, 0 CRC errors, 0 flaps in the last 24h",
    "show logging": "No warnings in the last 24h",
    "show processes cpu": "CPU utilization 5min: 12%",
    "show bgp summary": "BGP not configured",
    "show environment": "Power: OK (mains)  Temperature: 34C",
}


def _device(id, kind, site, ip, uplink=None, loss=0, latency=4.0, **outputs) -> SimulatedDevice:
    changed = {key.replace("_", " "): text for key, text in outputs.items()}
    return SimulatedDevice(
        info=Device(id=id, kind=kind, site=site, ip=ip, uplink=uplink),
        loss_pct=loss,
        latency_ms=latency,
        outputs=_HEALTHY | changed,
    )


# 192.0.2.0/24 is reserved for documentation (RFC 5737).
_DEVICES = [
    _device(
        "rtr-core-01",
        "router",
        "north-hub",
        "192.0.2.1",
        show_bgp_summary="Neighbor 192.0.2.3 (rtr-edge-03) state Idle, last reset 00:14:02",
        show_logging="%BGP-5-ADJCHANGE: neighbor 192.0.2.3 Down",
    ),
    _device(
        "rtr-edge-03",
        "router",
        "east-pop",
        "192.0.2.3",
        uplink="rtr-core-01",
        latency=9.0,
        show_bgp_summary="Neighbor 192.0.2.1 (rtr-core-01) state Active, 0 prefixes received",
        show_logging=(
            "%SYS-5-CONFIG_I: Configured from console 00:14:30 ago\n"
            "%TCP-6-BADAUTH: Invalid MD5 digest from 192.0.2.1:179 to 192.0.2.3"
        ),
    ),
    _device(
        "sw-dist-02",
        "switch",
        "north-hub",
        "192.0.2.12",
        uplink="rtr-core-01",
        loss=18,
        latency=140.0,
        show_processes_cpu="CPU utilization 5min: 97%  top process: ARP Input",
        show_logging=(
            "%SW_MATM-4-MACFLAP_NOTIF: Host 0000.5e00.5301 flapping between Gi0/3 and Gi0/7\n"
            "%STORM_CONTROL-3-FILTERED: Broadcast storm detected on Gi0/7"
        ),
    ),
    _device(
        "sw-access-12",
        "switch",
        "west-site",
        "192.0.2.22",
        uplink="rtr-core-01",
        loss=6,
        show_interfaces=(
            "Gi0/1 up/up, 48211 CRC errors, 37 flaps in the last 24h, Rx power -27.9 dBm"
        ),
        show_logging="%LINK-3-UPDOWN: Interface Gi0/1, changed state to down (x37)",
    ),
    _device(
        "rtr-site-07",
        "router",
        "hill-site",
        "192.0.2.6",
        uplink="rtr-core-01",
        latency=11.0,
        show_environment="Power: ON BATTERY since 03:41:00, 8% remaining  Temperature: 31C",
        show_logging="%PWR-2-MAINS_FAIL: Mains input lost, running on battery",
        show_interfaces="Gi0/2 (to enb-lte-07) down/down",
    ),
    _device("enb-lte-07", "lte", "hill-site", "192.0.2.7", uplink="rtr-site-07", loss=100),
]

_ALARMS = [
    Alarm(
        id="ALM-1001",
        device_id="rtr-edge-03",
        severity=Severity.CRITICAL,
        message="BGP session to rtr-core-01 down",
    ),
    Alarm(
        id="ALM-1002",
        device_id="sw-dist-02",
        severity=Severity.MAJOR,
        message="High latency and packet loss reported by downstream users",
    ),
    Alarm(
        id="ALM-1003",
        device_id="sw-access-12",
        severity=Severity.MINOR,
        message="Interface Gi0/1 unstable",
    ),
    Alarm(
        id="ALM-1004",
        device_id="enb-lte-07",
        severity=Severity.CRITICAL,
        message="Cell site not responding",
    ),
]

GROUND_TRUTH = {
    "ALM-1001": "bgp_md5_mismatch",
    "ALM-1002": "layer2_loop",
    "ALM-1003": "faulty_optical_link",
    "ALM-1004": "site_power_outage",
}


class Network:
    def __init__(self) -> None:
        self._devices = {device.info.id: device for device in _DEVICES}

    def alarms(self, severity: Severity | None = None) -> list[Alarm]:
        return [a for a in _ALARMS if severity is None or a.severity == severity]

    def device(self, device_id: str) -> Device:
        return self._get(device_id).info

    def ping(self, device_id: str) -> PingResult:
        device = self._get(device_id)
        reachable = device.loss_pct < 100
        return PingResult(
            device_id=device_id,
            reachable=reachable,
            packet_loss_pct=device.loss_pct,
            avg_latency_ms=device.latency_ms if reachable else None,
        )

    def run(self, device_id: str, command: str) -> CommandResult:
        device = self._get(device_id)
        command = " ".join(command.lower().split())
        if command not in ALLOWED_COMMANDS:
            raise NetworkError(
                f"Command refused: {command!r}. Allowed: {', '.join(ALLOWED_COMMANDS)}"
            )
        if device.loss_pct >= 100:
            raise NetworkError(f"SSH to {device_id} timed out: device unreachable")
        return CommandResult(device_id=device_id, command=command, output=device.outputs[command])

    def _get(self, device_id: str) -> SimulatedDevice:
        try:
            return self._devices[device_id]
        except KeyError:
            raise NetworkError(f"Unknown device: {device_id!r}") from None
