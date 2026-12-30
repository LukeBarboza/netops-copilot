"""Local dashboard: alarms, how the agent investigated them, and the approval of fixes.

It has no login, so it only accepts requests addressed to this computer.
"""

import json
from importlib.resources import files
from urllib.parse import urlsplit

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from netops.investigations import InvestigationStore
from netops.proposals import ProposalStore
from netops.simulator import DEFAULT_WORLD, NetworkError

LOCAL = ["localhost", "127.0.0.1"]
OPERATOR = "dashboard operator"
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def snapshot(proposals: ProposalStore, investigations: InvestigationStore) -> dict:
    network = proposals.network()
    active = {alarm.id for alarm in network.alarms()}
    fixes = [p.model_dump(mode="json") for p in proposals.list()]
    alarms = []
    for record in investigations.list():
        alarm_id = record.alarm.id
        alarms.append(
            record.model_dump(mode="json")
            | {
                "active": alarm_id in active,
                "proposals": [p for p in fixes if p["alarm_id"] == alarm_id],
            }
        )
    alarmed = {a["alarm"]["device_id"] for a in alarms if a["active"]}
    devices = []
    for device in DEFAULT_WORLD.devices:
        ping = network.ping(device.info.id)
        if not ping.reachable:
            status = "down"
        elif ping.packet_loss_pct or device.info.id in alarmed:
            status = "degraded"
        else:
            status = "ok"
        devices.append(device.info.model_dump() | {"status": status, "loss": ping.packet_loss_pct})
    return {"alarms": alarms, "devices": devices}


def build_app(proposals: ProposalStore, investigations: InvestigationStore) -> Starlette:
    page = files("netops").joinpath("dashboard.html").read_text("utf-8")

    def index(request: Request) -> HTMLResponse:
        return HTMLResponse(page, headers=HEADERS)

    def state(request: Request) -> JSONResponse:
        return JSONResponse(snapshot(proposals, investigations), headers=HEADERS)

    async def decide(request: Request) -> JSONResponse:
        # Another website open in the same browser must not be able to approve a fix.
        origin = request.headers.get("origin", "")
        if urlsplit(origin).netloc != request.headers["host"]:
            return JSONResponse({"error": "Request from another site refused"}, 403)
        try:
            decision = (await request.json())["decision"]
        except (json.JSONDecodeError, UnicodeDecodeError, KeyError, TypeError):
            decision = None
        if decision not in ("approve", "reject"):
            return JSONResponse({"error": "decision must be approve or reject"}, 400)
        try:
            run = proposals.approve if decision == "approve" else proposals.reject
            done = run(request.path_params["id"], OPERATOR)
        except NetworkError as error:
            return JSONResponse({"error": str(error)}, 409)
        return JSONResponse(done.model_dump(mode="json"))

    return Starlette(
        routes=[
            Route("/", index),
            Route("/api/state", state),
            Route("/api/proposals/{id:int}/decision", decide, methods=["POST"]),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=LOCAL)],
    )
