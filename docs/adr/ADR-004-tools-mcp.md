# ADR-004 — Typed tools behind an MCP server, actions need signed approvals

**Status:** accepted · **Criteria:** C4, C12

**Decision.**
- 10 tools, each with a Pydantic input schema (enums for services/flags, bounded windows, no raw
  PromQL/LogQL), a `ToolResult` envelope and a structured error (`VALIDATION_ERROR`, `TIMEOUT`,
  `UPSTREAM_ERROR`, `MALFORMED_RESPONSE`, `FORBIDDEN`, …) with a `retryable` bit.
- Every call: validation → timeout (6 s) → up to 2 retries with exponential backoff + jitter on
  retryable errors → 2,400-char output budget → OTel span + metrics. The wrapper never raises into the loop.
- System tools run in the **mcp-ops** MCP server (streamable HTTP). It is the only container with the
  flag file mounted and with Docker access, and Docker goes through `docker-socket-proxy` that allows
  nothing but container restarts (least privilege / sandboxing).
- Action tools on the server require an HMAC token minted by the agent's safety gate for that exact
  tool+arguments+approval id. A model that calls the action tool directly is refused.
- The first two calls (health of alerted service + recent changes) are made deterministically by triage
  in parallel: every investigation started that way, and it saves one LLM call per session.
