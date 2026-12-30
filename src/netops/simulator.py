"""A small simulated telecom network. All devices, sites and faults are fictional.

Each fault scenario has a hidden root cause (`GROUND_TRUTH`). It exists only to score
the agent later and must never be reachable through the MCP tools.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

from pydantic import BaseModel, Field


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


class ActionKind(StrEnum):
    SHUTDOWN_INTERFACE = "shutdown_interface"
    SYNC_BGP_PASSWORD = "sync_bgp_password"
    RESTART_DEVICE = "restart_device"
    SEND_TECHNICIAN = "send_technician"


class Action(BaseModel, frozen=True):
    kind: ActionKind
    device_id: str
    target: str | None = Field(
        default=None,
        description="Interface for shutdown_interface, such as Gi0/1. "
        "Neighbor device id for sync_bgp_password. Empty for the others.",
    )

    @property
    def is_site_visit(self) -> bool:
        return self.kind is ActionKind.SEND_TECHNICIAN

    def __str__(self) -> str:
        return " ".join(filter(None, [self.kind, self.device_id, self.target]))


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


def make_device(id, kind, site, ip, uplink=None, loss=0, latency=4.0, **outputs) -> SimulatedDevice:
    changed = {key.replace("_", " "): text for key, text in outputs.items()}
    return SimulatedDevice(
        info=Device(id=id, kind=kind, site=site, ip=ip, uplink=uplink),
        loss_pct=loss,
        latency_ms=latency,
        outputs=_HEALTHY | changed,
    )


# 192.0.2.0/24 is reserved for documentation (RFC 5737).
_DEVICES = [
    make_device(
        "rtr-core-01",
        "router",
        "north-hub",
        "192.0.2.1",
        show_bgp_summary="Neighbor 192.0.2.3 (rtr-edge-03) state Idle, last reset 00:14:02",
        show_logging="%BGP-5-ADJCHANGE: neighbor 192.0.2.3 Down",
    ),
    make_device(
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
    make_device(
        "sw-dist-02",
        "switch",
        "north-hub",
        "192.0.2.12",
        uplink="rtr-core-01",
        loss=18,
        latency=140.0,
        show_interfaces=(
            "Gi0/1 up/up (uplink to rtr-core-01)\n"
            "Gi0/3 up/up (downlink to office floor 3)\n"
            "Gi0/7 up/up (access port, no description)"
        ),
        show_processes_cpu="CPU utilization 5min: 97%  top process: ARP Input",
        show_logging=(
            "%SW_MATM-4-MACFLAP_NOTIF: Host 0000.5e00.5301 flapping between Gi0/3 and Gi0/7\n"
            "%STORM_CONTROL-3-FILTERED: Broadcast storm detected on Gi0/7"
        ),
    ),
    make_device(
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
    make_device(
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
    make_device("enb-lte-07", "lte", "hill-site", "192.0.2.7", uplink="rtr-site-07", loss=100),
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


@dataclass(frozen=True)
class World:
    """The devices and alarms of one simulated network."""

    devices: Sequence[SimulatedDevice]
    alarms: Sequence[Alarm]


DEFAULT_WORLD = World(_DEVICES, _ALARMS)

_LOOP_PORTS = {"Gi0/3", "Gi0/7"}
_BGP_PEERS = {"rtr-core-01", "rtr-edge-03"}


class Network:
    """The network after `applied` actions. Building it twice gives the same state."""

    def __init__(self, applied: Sequence[Action] = (), world: World = DEFAULT_WORLD) -> None:
        self._devices = {device.info.id: device for device in world.devices}
        self._alarms = world.alarms
        self._cleared: set[str] = set()
        for action in applied:
            self._apply(action)

    def alarms(self, severity: Severity | None = None) -> list[Alarm]:
        return [
            alarm
            for alarm in self._alarms
            if alarm.id not in self._cleared and severity in (None, alarm.severity)
        ]

    def device(self, device_id: str) -> Device:
        return self._get(device_id).info

    def reachable_devices(self) -> set[str]:
        return {id for id, device in self._devices.items() if device.loss_pct < 100}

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

    def validate(self, action: Action) -> None:
        self._get(action.device_id)
        if action.kind is ActionKind.SHUTDOWN_INTERFACE:
            if not re.fullmatch(r"Gi\d+/\d+", action.target or ""):
                raise NetworkError("shutdown_interface needs an interface such as Gi0/1")
        elif action.kind is ActionKind.SYNC_BGP_PASSWORD:
            if not action.target or action.target == action.device_id:
                raise NetworkError("sync_bgp_password needs the neighbor device id")
            self._get(action.target)
        elif action.target:
            raise NetworkError(f"{action.kind} takes no target")
        if not action.is_site_visit and self._get(action.device_id).loss_pct >= 100:
            raise NetworkError(
                f"{action.device_id} is unreachable, so {action.kind} cannot run remotely"
            )

    def _apply(self, action: Action) -> None:
        """Actions without a rule here, such as a restart, leave the faults in place."""
        port = (action.device_id, action.target)
        if action.kind is ActionKind.SHUTDOWN_INTERFACE and port[0] == "sw-dist-02":
            if action.target in _LOOP_PORTS:
                self._cleared.add("ALM-1002")
                self._change(
                    "sw-dist-02",
                    loss_pct=0,
                    latency_ms=4.0,
                    show_processes_cpu="CPU utilization 5min: 14%",
                    show_logging=f"%LINK-5-CHANGED: {action.target} administratively down",
                )
            elif action.target == "Gi0/1":
                self._change("sw-dist-02", loss_pct=100)
        elif action.kind is ActionKind.SYNC_BGP_PASSWORD and set(port) == _BGP_PEERS:
            self._cleared.add("ALM-1001")
            for device_id in _BGP_PEERS:
                self._change(
                    device_id,
                    show_bgp_summary="1 neighbor, state Established, prefixes received",
                    show_logging="%BGP-5-ADJCHANGE: neighbor Up",
                )

    def _change(self, device_id: str, **changes) -> None:
        device = self._get(device_id)
        outputs = {k.replace("_", " "): v for k, v in changes.items() if k.startswith("show_")}
        fields = {k: v for k, v in changes.items() if not k.startswith("show_")}
        self._devices[device_id] = replace(device, outputs=device.outputs | outputs, **fields)

    def _get(self, device_id: str) -> SimulatedDevice:
        try:
            return self._devices[device_id]
        except KeyError:
            raise NetworkError(f"Unknown device: {device_id!r}") from None
