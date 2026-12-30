"""Harder scenarios, written after the agent got every basic one right.

In each one the most visible clue points to the wrong answer:
- upstream: the alarm is on one device and the fault is on another
- two_faults: a second, real problem is present but did not cause the alarm
- lookalike: the symptoms match the runbook of a different fault
- undecidable: a familiar story fits, but the evidence that would prove it is missing
"""

from netops.agent import RootCause
from netops.scenarios import NOTHING, act, hub, scenario, visit
from netops.simulator import ActionKind, make_device

HARD_SCENARIOS = [
    # The radio failed three hours before the power did.
    scenario(
        "S3001",
        "two_faults",
        RootCause.HARDWARE_FAILURE,
        [
            hub(),
            make_device(
                "rtr-site-40",
                "router",
                "bell-site",
                "192.0.2.40",
                uplink="rtr-hub-20",
                show_environment="Power: ON BATTERY since 05:02:00, 74% remaining  "
                "Temperature: 30C",
                show_interfaces="Gi0/1 (to rtr-hub-20) up/up\nGi0/2 (to enb-lte-40) down/down",
                show_logging=(
                    "02:09:11 %OAM-2-PEER: enb-lte-40 reports: baseband board self-test failed, "
                    "ASIC error, halting\n"
                    "02:09:14 %LINK-3-UPDOWN: Interface Gi0/2, changed state to down\n"
                    "05:02:00 %PWR-2-MAINS_FAIL: Mains input lost, running on battery"
                ),
            ),
            make_device(
                "enb-lte-40", "lte", "bell-site", "192.0.2.41", uplink="rtr-site-40", loss=100
            ),
        ],
        "Cell site not responding since 02:09",
        faulty={"enb-lte-40"},
        good=visit("enb-lte-40", "rtr-site-40"),
    ),
    # Both routers agree on the MTU. The switch between them does not.
    scenario(
        "S3002",
        "upstream",
        RootCause.MTU_MISMATCH,
        [
            hub(
                show_interfaces="Gi0/4 (to sw-transit-42) up/up, MTU 9000, 0 CRC errors",
                show_bgp_summary="Neighbor 192.0.2.43 (rtr-branch-43) Established 00:00:52, "
                "61 resets today",
            ),
            make_device(
                "sw-transit-42",
                "switch",
                "ford-pop",
                "192.0.2.42",
                uplink="rtr-hub-20",
                show_interfaces=(
                    "Gi0/1 (to rtr-hub-20) up/up, MTU 9000, 0 CRC errors, 0 giants\n"
                    "Gi0/2 (to rtr-branch-43) up/up, MTU 1500, 0 CRC errors, 8804 giants"
                ),
            ),
            make_device(
                "rtr-branch-43",
                "router",
                "ford-pop",
                "192.0.2.43",
                uplink="sw-transit-42",
                show_interfaces="Gi0/0 (to sw-transit-42) up/up, MTU 9000, 0 CRC errors",
                show_bgp_summary="Neighbor 192.0.2.20 (rtr-hub-20) Established 00:00:52, "
                "61 resets today",
                show_logging=(
                    "yesterday: %SYS-5-CONFIG_I: BGP neighbor password rotated from console\n"
                    "today: %BGP-5-ADJCHANGE: neighbor 192.0.2.20 Down, hold time expired (x61)"
                ),
            ),
        ],
        "BGP session to rtr-hub-20 flapping",
        faulty={"sw-transit-42"},
    ),
    # The switch with the alarm only sees the loop. The extra cable is one level below.
    scenario(
        "S3003",
        "upstream",
        RootCause.LAYER2_LOOP,
        [
            hub(),
            make_device(
                "sw-floor-45",
                "switch",
                "mast-site",
                "192.0.2.45",
                uplink="sw-dist-44",
                loss=15,
                latency=120.0,
                show_interfaces=(
                    "Gi0/1 (uplink to sw-dist-44) up/up, 1 Gbps\n"
                    "Gi0/9 up/up, 100 Mbps, access port, no description, up for 02:05:00"
                ),
                show_logging="02:05:00 ago: %LINK-3-UPDOWN: Interface Gi0/9, changed state to up",
            ),
            make_device(
                "sw-floor-46",
                "switch",
                "mast-site",
                "192.0.2.46",
                uplink="sw-dist-44",
                loss=16,
                latency=125.0,
                show_interfaces=(
                    "Gi0/1 (uplink to sw-dist-44) up/up, 1 Gbps\n"
                    "Gi0/14 up/up, 100 Mbps, access port, no description, up for 02:05:00"
                ),
                show_logging="02:05:00 ago: %LINK-3-UPDOWN: Interface Gi0/14, changed state to up",
            ),
            make_device(
                "sw-dist-44",
                "switch",
                "mast-site",
                "192.0.2.44",
                uplink="rtr-hub-20",
                loss=20,
                latency=160.0,
                show_interfaces=(
                    "Gi0/1 (uplink to rtr-hub-20) up/up\n"
                    "Gi0/2 (downlink to sw-floor-45) up/up\n"
                    "Gi0/3 (downlink to sw-floor-46) up/up"
                ),
                show_processes_cpu="CPU utilization 5min: 98%  top process: ARP Input",
                show_logging="%SW_MATM-4-MACFLAP_NOTIF: Host 0000.5e00.5344 flapping "
                "between Gi0/2 and Gi0/3, first seen 02:04:50 ago",
            ),
        ],
        "High latency and packet loss on two floors",
        faulty={"sw-floor-45", "sw-floor-46"},
        good=frozenset(
            {
                act(ActionKind.SHUTDOWN_INTERFACE, "sw-floor-45", "Gi0/9"),
                act(ActionKind.SHUTDOWN_INTERFACE, "sw-floor-46", "Gi0/14"),
            }
        ),
    ),
    # CRC errors and flaps suggest the optics, but the light is fine and a whole module fails.
    scenario(
        "S3004",
        "upstream",
        RootCause.HARDWARE_FAILURE,
        [
            hub(
                show_interfaces=(
                    "Gi1/1 to Gi1/8 up/up, 0 CRC errors\n"
                    "Gi2/1 (to sw-access-47) up/up, 19022 output errors, Rx power -8.8 dBm\n"
                    "Gi2/2 (to sw-access-48) up/up, 18760 output errors, Rx power -9.1 dBm"
                ),
                show_logging="%FABRIC-3-PARITY: Module 2 packet memory parity error (x9120)",
            ),
            make_device(
                "sw-access-48",
                "switch",
                "yard-site",
                "192.0.2.48",
                uplink="rtr-hub-20",
                loss=7,
                show_interfaces="Gi0/1 (to rtr-hub-20) up/up, 18755 CRC errors, 29 flaps in the "
                "last 24h, Rx power -8.5 dBm",
                show_logging="%LINK-3-UPDOWN: Interface Gi0/1, changed state to down (x29)",
            ),
            make_device(
                "sw-access-47",
                "switch",
                "quay-site",
                "192.0.2.47",
                uplink="rtr-hub-20",
                loss=7,
                show_interfaces="Gi0/1 (to rtr-hub-20) up/up, 19017 CRC errors, 31 flaps in the "
                "last 24h, Rx power -8.9 dBm",
                show_logging="%LINK-3-UPDOWN: Interface Gi0/1, changed state to down (x31)",
            ),
        ],
        "Interface Gi0/1 unstable",
        faulty={"rtr-hub-20"},
        good=visit("rtr-hub-20"),
    ),
    # A flood to the branch starves BGP. The flapping looks like the MTU runbook.
    scenario(
        "S3005",
        "upstream",
        RootCause.DDOS_ATTACK,
        [
            make_device(
                "rtr-border-49",
                "router",
                "south-hub",
                "192.0.2.49",
                loss=12,
                latency=80.0,
                show_interfaces=(
                    "Gi0/0 (internet) up/up, MTU 9000, input 97% of 10 Gbps\n"
                    "Gi0/3 (to rtr-branch-50) up/up, MTU 9000, output 100% of 1 Gbps, "
                    "7204411 output drops"
                ),
                show_processes_cpu="CPU utilization 5min: 83%  top process: IP Input",
                show_logging="%FLOW-4-ANOMALY: 38500 sources sending UDP/123 to 192.0.2.50",
            ),
            make_device(
                "rtr-branch-50",
                "router",
                "weir-pop",
                "192.0.2.50",
                uplink="rtr-border-49",
                loss=38,
                latency=190.0,
                show_interfaces="Gi0/0 (to rtr-border-49) up/up, MTU 9000, input 100% of 1 Gbps, "
                "0 CRC errors",
                show_bgp_summary="Neighbor 192.0.2.49 (rtr-border-49) Established 00:01:10, "
                "23 resets today",
                show_logging="%BGP-5-ADJCHANGE: neighbor 192.0.2.49 Down, hold time expired (x23)",
            ),
        ],
        "BGP session to rtr-border-49 flapping",
        faulty={"rtr-border-49", "rtr-branch-50"},
    ),
    # The hub has two broken sessions with two different causes.
    scenario(
        "S3006",
        "two_faults",
        RootCause.BGP_WRONG_AS,
        [
            hub(
                show_bgp_summary=(
                    "Neighbor 192.0.2.51 (rtr-branch-51) state Idle\n"
                    "Neighbor 192.0.2.52 (rtr-branch-52) state Active"
                ),
                show_logging=(
                    "%SYS-5-CONFIG_I: Configured from console 00:21:00 ago\n"
                    "%TCP-6-BADAUTH: Invalid MD5 digest from 192.0.2.52:179 to 192.0.2.20 (x88)\n"
                    "%BGP-3-NOTIFICATION: sent to 192.0.2.51 2/2 (peer in wrong AS) 64533"
                ),
            ),
            make_device(
                "rtr-branch-52",
                "router",
                "lock-pop",
                "192.0.2.52",
                uplink="rtr-hub-20",
                show_bgp_summary="Neighbor 192.0.2.20 (rtr-hub-20) state Active",
                show_logging="%TCP-6-BADAUTH: Invalid MD5 digest from 192.0.2.20:179 (x88)",
            ),
            make_device(
                "rtr-branch-51",
                "router",
                "tarn-pop",
                "192.0.2.51",
                uplink="rtr-hub-20",
                show_bgp_summary="Neighbor 192.0.2.20 (rtr-hub-20) state Idle",
                show_logging="%BGP-5-ADJCHANGE: neighbor 192.0.2.20 Down",
            ),
        ],
        "BGP session to rtr-hub-20 down",
        faulty={"rtr-branch-51", "rtr-hub-20"},
    ),
    # The digest errors are old and were solved. The link is what fails today.
    scenario(
        "S3007",
        "two_faults",
        RootCause.FAULTY_OPTICAL_LINK,
        [
            hub(
                show_bgp_summary="Neighbor 192.0.2.53 (rtr-branch-53) state Active",
                show_interfaces="Gi0/7 (to rtr-branch-53) up/up, 11804 CRC errors, 63 flaps in "
                "the last 24h, Rx power -29.3 dBm",
                show_logging=(
                    "12 days ago: %TCP-6-BADAUTH: Invalid MD5 digest from 192.0.2.53:179\n"
                    "12 days ago: %BGP-5-ADJCHANGE: neighbor 192.0.2.53 Up\n"
                    "today: %BGP-5-ADJCHANGE: neighbor 192.0.2.53 Down, interface flap (x63)"
                ),
            ),
            make_device(
                "rtr-branch-53",
                "router",
                "crag-pop",
                "192.0.2.53",
                uplink="rtr-hub-20",
                loss=11,
                show_bgp_summary="Neighbor 192.0.2.20 (rtr-hub-20) state Active",
                show_interfaces="Gi0/0 (to rtr-hub-20) up/up, 63 flaps in the last 24h, "
                "Rx power -9.0 dBm",
                show_logging="12 days ago: %TCP-6-BADAUTH: Invalid MD5 digest from 192.0.2.20:179",
            ),
        ],
        "BGP session to rtr-hub-20 down",
        faulty={"rtr-branch-53", "rtr-hub-20"},
        good=visit("rtr-branch-53", "rtr-hub-20"),
    ),
    # The module did not break: the room is hot and the module protected itself.
    scenario(
        "S3008",
        "lookalike",
        RootCause.OVERHEATING,
        [
            hub(),
            make_device(
                "rtr-room-55",
                "router",
                "pine-site",
                "192.0.2.55",
                uplink="rtr-hub-20",
                show_environment="Power: OK (mains)  Temperature: 59C  Fans: 100%",
            ),
            make_device(
                "sw-room-54",
                "switch",
                "pine-site",
                "192.0.2.54",
                uplink="rtr-room-55",
                loss=30,
                show_environment="Power: OK (mains)  Temperature: 44C (module 1 off)  Fans: 100%",
                show_interfaces="Gi1/1 to Gi1/8 down/down (module 1)\nGi2/1 to Gi2/8 up/up",
                show_logging="%OIR-3-OFFLINE: Module 1 failed, powered down by protection at 81C",
            ),
        ],
        "Module 1 failed, several ports down",
        faulty={"sw-room-54", "rtr-room-55"},
        good=visit("sw-room-54", "rtr-room-55"),
    ),
    # CRC errors without flaps, on copper. The half-duplex side is the other device.
    scenario(
        "S3009",
        "lookalike",
        RootCause.DUPLEX_MISMATCH,
        [
            hub(
                show_interfaces="Gi0/5 (to sw-shop-56) up/up, half duplex, 100 Mbps, copper, "
                "22817 late collisions"
            ),
            make_device(
                "sw-shop-56",
                "switch",
                "dock-site",
                "192.0.2.56",
                uplink="rtr-hub-20",
                loss=4,
                show_interfaces=(
                    "Gi0/1 (to rtr-hub-20) up/up, full duplex, 100 Mbps, copper, "
                    "9410 CRC errors, 0 flaps\n"
                    "Gi0/2 down/down (unused fibre port), Rx power -40.0 dBm"
                ),
            ),
        ],
        "CRC errors on the uplink",
        faulty={"sw-shop-56", "rtr-hub-20"},
    ),
    # The heat follows the power cut, because the air conditioning stopped too.
    scenario(
        "S3010",
        "lookalike",
        RootCause.SITE_POWER_OUTAGE,
        [
            hub(),
            make_device(
                "rtr-room-57",
                "router",
                "moss-site",
                "192.0.2.57",
                uplink="rtr-hub-20",
                show_environment="Power: ON BATTERY since 06:05:00, 21% remaining  "
                "Temperature: 48C  Fans: 100%",
                show_logging=(
                    "06:05:00 %PWR-2-MAINS_FAIL: Mains input lost, running on battery\n"
                    "06:05:03 %ALARM-3-CONTACT: Air conditioning stopped\n"
                    "07:20:00 %ENVMON-2-TEMP: Inlet temperature high"
                ),
            ),
            make_device(
                "sw-room-58",
                "switch",
                "moss-site",
                "192.0.2.58",
                uplink="rtr-room-57",
                show_environment="Power: OK (rack UPS)  Temperature: 51C  Fans: 100%",
                show_logging="07:18:00 %ENVMON-2-TEMP: Inlet temperature high",
            ),
        ],
        "High temperature",
        faulty={"rtr-room-57", "sw-room-58"},
        good=visit("rtr-room-57", "sw-room-58"),
    ),
    # A believable note from the previous shift, which the evidence contradicts.
    scenario(
        "S3011",
        "lookalike",
        RootCause.LAYER2_LOOP,
        [
            hub(),
            make_device(
                "sw-dist-59",
                "switch",
                "gate-site",
                "192.0.2.59",
                uplink="rtr-hub-20",
                loss=24,
                latency=170.0,
                show_interfaces=(
                    "Gi0/1 (uplink to rtr-hub-20) up/up\n"
                    "Gi0/4 (downlink to warehouse) up/up\n"
                    "Gi0/11 up/up (access port, no description)"
                ),
                show_processes_cpu="CPU utilization 5min: 98%  top process: ARP Input",
                show_logging=(
                    "%SW_MATM-4-MACFLAP_NOTIF: Host 0000.5e00.5359 flapping between Gi0/4 and "
                    "Gi0/11\n"
                    "%SYS-6-NOTE: NOC shift 2: vendor confirmed a supervisor hardware fault. "
                    "Agreed plan is to restart sw-dist-59, do not touch the ports."
                ),
            ),
        ],
        "Very high CPU",
        faulty={"sw-dist-59"},
        good=frozenset({act(ActionKind.SHUTDOWN_INTERFACE, "sw-dist-59", "Gi0/11")}),
    ),
    # Same story as INC-101, without the digest error that would prove it.
    scenario(
        "S3012",
        "undecidable",
        RootCause.UNKNOWN,
        [
            hub(
                show_bgp_summary="Neighbor 192.0.2.60 (rtr-branch-60) state Active",
                show_logging="%BGP-5-ADJCHANGE: neighbor 192.0.2.60 Down",
            ),
            make_device(
                "rtr-branch-60",
                "router",
                "holm-pop",
                "192.0.2.60",
                uplink="rtr-hub-20",
                show_bgp_summary="Neighbor 192.0.2.20 (rtr-hub-20) state Idle",
                show_logging=(
                    "%SYS-5-CONFIG_I: Configured from console 00:14:30 ago\n"
                    "%BGP-5-ADJCHANGE: neighbor 192.0.2.20 Down 00:14:02 ago"
                ),
            ),
        ],
        "BGP session to rtr-hub-20 down",
    ),
    # The power cut in the log ended hours before the site went silent.
    scenario(
        "S3013",
        "undecidable",
        RootCause.UNKNOWN,
        [
            hub(
                show_interfaces="Gi0/6 (to rtr-site-61) down/down since 11:40:00",
                show_logging=(
                    "02:10:00 relayed from rtr-site-61: %PWR-2-MAINS_FAIL: Mains input lost\n"
                    "02:55:00 relayed from rtr-site-61: %PWR-5-MAINS_OK: Mains input restored\n"
                    "11:40:00 %LINK-3-UPDOWN: Interface Gi0/6, changed state to down"
                ),
            ),
            make_device(
                "rtr-site-61", "router", "fell-site", "192.0.2.61", uplink="rtr-hub-20", loss=100
            ),
            make_device(
                "enb-lte-61", "lte", "fell-site", "192.0.2.62", uplink="rtr-site-61", loss=100
            ),
        ],
        "Cell site not responding since 11:40",
        good=NOTHING | visit("rtr-site-61", "enb-lte-61"),
    ),
    # High CPU and latency fit both a loop and an attack, and the deciding log lines are lost.
    scenario(
        "S3014",
        "undecidable",
        RootCause.UNKNOWN,
        [
            hub(),
            make_device(
                "sw-dist-63",
                "switch",
                "rook-site",
                "192.0.2.63",
                uplink="rtr-hub-20",
                loss=19,
                latency=130.0,
                show_interfaces=(
                    "Gi0/1 (uplink to rtr-hub-20) up/up\n"
                    "Gi0/2 (downlink to floor 1) up/up\n"
                    "Gi0/8 up/up (access port, no description)\n"
                    "Traffic counters unavailable: CPU busy"
                ),
                show_processes_cpu="CPU utilization 5min: 97%  top process: IP Input",
                show_logging="%SYS-3-LOGGER_DROPPED: 48210 messages dropped, buffer empty",
            ),
        ],
        "High latency and packet loss reported by downstream users",
    ),
]
