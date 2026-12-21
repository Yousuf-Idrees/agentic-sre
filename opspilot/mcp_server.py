"""OpsPilot MCP server ("mcp-ops") — the only component with access to the system under operation.

Least privilege / sandboxing (C4, C12):
  * the agent container has NO access to the flag file or Docker; it can only call this server
  * read tools are open; action tools require an HMAC-signed approval token minted by the agent's
    safety gate, so a hijacked model calling the action tool directly is refused
  * Docker access goes through docker-socket-proxy that only allows container restarts
  * /admin/faults lets an operator (or the professor) break any tool on purpose for the demo
Transport: MCP streamable HTTP on :8100/mcp.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from opspilot import telemetry
from opspilot.mcp_server_sign import sign
from opspilot.tools import schemas as S
from opspilot.tools.backends import LiveBackend
from opspilot.tools.core import ToolBox

telemetry.setup("opspilot-mcp")
mcp = FastMCP("opspilot-ops", host="0.0.0.0", port=8100, stateless_http=True, json_response=True)
box = ToolBox(LiveBackend())
APPROVAL_KEY = os.getenv("OPSPILOT_APPROVAL_KEY", "")


async def _run(name: str, args: dict) -> str:
    return (await box.call(name, args, actor="mcp")).model_dump_json(exclude_none=True)


@mcp.tool(description=box.specs["list_services"].description)
async def list_services() -> str:
    return await _run("list_services", {})


@mcp.tool(description=box.specs["get_service_health"].description)
async def get_service_health(service: str, window_minutes: int = 5) -> str:
    return await _run("get_service_health", {"service": service, "window_minutes": window_minutes})


@mcp.tool(description=box.specs["get_error_logs"].description)
async def get_error_logs(service: str, window_minutes: int = 5, contains: str | None = None, limit: int = 15) -> str:
    return await _run("get_error_logs", {"service": service, "window_minutes": window_minutes,
                                         "contains": contains, "limit": limit})


@mcp.tool(description=box.specs["search_traces"].description)
async def search_traces(service: str, window_minutes: int = 5, only_errors: bool = True,
                        min_duration_ms: int | None = None, limit: int = 5) -> str:
    return await _run("search_traces", {"service": service, "window_minutes": window_minutes,
                                        "only_errors": only_errors, "min_duration_ms": min_duration_ms, "limit": limit})


@mcp.tool(description=box.specs["get_resource_usage"].description)
async def get_resource_usage(service: str) -> str:
    return await _run("get_resource_usage", {"service": service})


@mcp.tool(description=box.specs["get_recent_changes"].description)
async def get_recent_changes(window_minutes: int = 120) -> str:
    return await _run("get_recent_changes", {"window_minutes": window_minutes})


def _check_token(tool: str, args: dict, approval_id: str, token: str) -> str | None:
    if not APPROVAL_KEY:
        return "server has no approval key configured; actions disabled"
    if not hmac.compare_digest(sign(tool, args, approval_id, APPROVAL_KEY), token or ""):
        telemetry.count("guard.blocks", {"guard": "mcp_approval_token", "pattern": tool})
        return "missing or invalid approval token: action refused"
    return None


@mcp.tool(description=box.specs["disable_feature_flag"].description + " Requires approval_id + approval_token.")
async def disable_feature_flag(flag: str, reason: str, approval_id: str = "", approval_token: str = "") -> str:
    args = {"flag": flag, "reason": reason}
    if err := _check_token("disable_feature_flag", args, approval_id, approval_token):
        return S.ToolResult(ok=False, tool="disable_feature_flag",
                            error=S.ToolError(code=S.ErrorCode.FORBIDDEN, message=err)).model_dump_json()
    return await _run("disable_feature_flag", args)


@mcp.tool(description=box.specs["restart_service"].description + " Requires approval_id + approval_token.")
async def restart_service(service: str, reason: str, approval_id: str = "", approval_token: str = "") -> str:
    args = {"service": service, "reason": reason}
    if err := _check_token("restart_service", args, approval_id, approval_token):
        return S.ToolResult(ok=False, tool="restart_service",
                            error=S.ToolError(code=S.ErrorCode.FORBIDDEN, message=err)).model_dump_json()
    return await _run("restart_service", args)


# ---------------- admin: fault injection for demos ("break a tool") ----------------
@mcp.custom_route("/admin/faults", methods=["GET", "POST", "DELETE"])
async def faults(request: Request):
    if request.method == "POST":
        body = await request.json()   # {"tool": "get_error_logs", "mode": "timeout|error|malformed|slow"}
        if body.get("tool") not in box.specs or body.get("mode") not in ("timeout", "error", "malformed", "slow"):
            return JSONResponse({"error": "tool must be a known tool, mode one of timeout|error|malformed|slow"}, 400)
        box.faults[body["tool"]] = body["mode"]
    elif request.method == "DELETE":
        box.faults.clear()
    return JSONResponse({"faults": box.faults})


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request):
    return JSONResponse({"ok": True, "tools": list(box.specs), "faults": box.faults})


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
