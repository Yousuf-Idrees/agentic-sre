"""Agent-side ToolBox that executes system tools on the remote MCP server (mcp-ops).

Validation, timeouts, retries, loop/budget guards and telemetry stay identical to the in-process
ToolBox (same base class), only the transport changes. Knowledge search and escalation stay local
to the agent (they need per-user memory and the incident store)."""
from __future__ import annotations

import json
import os

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from opspilot import config
from opspilot.mcp_server_sign import sign
from opspilot.tools.backends import BackendError
from opspilot.tools.core import ToolBox

LOCAL = {"search_runbooks", "escalate_to_human"}


class _NoBackend:
    name = "mcp"


class McpToolBox(ToolBox):
    def __init__(self, url: str = config.MCP_URL, **kw):
        self.url = url
        self.key = os.getenv("OPSPILOT_APPROVAL_KEY", "")
        super().__init__(backend=_NoBackend(), **kw)

    async def _invoke(self, spec, parsed, approval_id: str = ""):
        if spec.name in LOCAL:
            return await super()._invoke(spec, parsed, approval_id)
        args = parsed.model_dump(exclude_none=True)
        if spec.kind == "action":
            if not approval_id:
                raise BackendError("FORBIDDEN", "actions need an approval id from the safety gate", False)
            args = {**args, "approval_id": approval_id, "approval_token": sign(spec.name, parsed.model_dump(exclude_none=True), approval_id, self.key)}
        try:
            async with streamablehttp_client(self.url, timeout=self.timeout_s) as (r, w, _):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    res = await s.call_tool(spec.name, args)
        except BackendError:
            raise
        except Exception as e:
            raise BackendError("UPSTREAM_ERROR", f"mcp-ops unreachable: {type(e).__name__}", True) from e
        text = "".join(getattr(c, "text", "") for c in res.content)
        try:
            env = json.loads(text)
        except ValueError as e:
            raise BackendError("MALFORMED_RESPONSE", "mcp-ops returned non-JSON", True) from e
        if not env.get("ok"):
            err = env.get("error") or {}
            raise BackendError(err.get("code", "UPSTREAM_ERROR"), err.get("message", "remote tool failed"),
                               bool(err.get("retryable")))
        return env.get("data")
