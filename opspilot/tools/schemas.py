"""Typed tool contracts (C4). Every tool input is a Pydantic model validated before
execution; every output is a ToolResult envelope with a structured error."""
from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

# Services of the Astronomy Shop the agent may look at.
SERVICES = [
    "ad", "cart", "checkout", "currency", "email", "frontend", "frontend-proxy",
    "image-provider", "payment", "product-catalog", "quote", "recommendation",
    "shipping", "valkey-cart", "flagd",
]
# Least privilege: data stores and the flag service itself can never be restarted.
RESTARTABLE = [s for s in SERVICES if s not in ("valkey-cart", "flagd")]

# Fault flags shipped with the shop. The agent may only turn them OFF.
FAULT_FLAGS = [
    "adFailure", "adHighCpu", "adManualGc", "cartFailure", "emailMemoryLeak",
    "failedReadinessProbe", "imageSlowLoad", "intlShippingSlowdown",
    "loadGeneratorFloodHomepage", "paymentFailure", "paymentUnreachable",
    "productCatalogFailure", "productCatalogLockContention",
    "recommendationCacheFailure", "valkeyMemoryPressure",
]

ServiceName = Literal[tuple(SERVICES)]  # type: ignore[valid-type]


class ErrorCode(str, Enum):
    VALIDATION = "VALIDATION_ERROR"      # bad arguments -> model should fix and retry
    TIMEOUT = "TIMEOUT"                  # backend too slow -> retryable
    UPSTREAM = "UPSTREAM_ERROR"          # backend 5xx / connection error -> retryable
    NOT_FOUND = "NOT_FOUND"
    FORBIDDEN = "FORBIDDEN"              # policy / least-privilege refusal
    MALFORMED = "MALFORMED_RESPONSE"     # backend returned garbage
    NEEDS_APPROVAL = "NEEDS_APPROVAL"


class ToolError(BaseModel):
    code: ErrorCode
    message: str
    retryable: bool = False


class ToolResult(BaseModel):
    ok: bool
    tool: str
    data: Optional[Any] = None
    error: Optional[ToolError] = None
    latency_ms: float = 0.0
    attempts: int = 1


# ---------- inputs ----------
class Window(BaseModel):
    window_minutes: int = Field(5, ge=1, le=60, description="Look-back window in minutes (1-60).")


class ServiceHealthIn(Window):
    service: ServiceName = Field(..., description="Shop service name, e.g. 'checkout'.")


class ErrorLogsIn(Window):
    service: ServiceName
    contains: Optional[str] = Field(None, max_length=80, description="Optional substring filter.")
    limit: int = Field(15, ge=1, le=50)

    @field_validator("contains")
    @classmethod
    def no_query_syntax(cls, v: Optional[str]) -> Optional[str]:
        if v and any(c in v for c in '`"{}|'):
            raise ValueError("contains must be plain text (no LogQL syntax)")
        return v


class TracesIn(Window):
    service: ServiceName
    only_errors: bool = True
    min_duration_ms: Optional[int] = Field(None, ge=0, le=120000)
    limit: int = Field(5, ge=1, le=20)


class ResourceIn(BaseModel):
    service: ServiceName


class ChangesIn(BaseModel):
    window_minutes: int = Field(120, ge=1, le=1440)


class NoArgs(BaseModel):
    pass


class DisableFlagIn(BaseModel):
    flag: Literal[tuple(FAULT_FLAGS)]  # type: ignore[valid-type]
    reason: str = Field(..., min_length=5, max_length=300)


class RestartIn(BaseModel):
    service: Literal[tuple(RESTARTABLE)]  # type: ignore[valid-type]
    reason: str = Field(..., min_length=5, max_length=300)


class EscalateIn(BaseModel):
    summary: str = Field(..., min_length=5, max_length=600)
    severity: Literal["sev1", "sev2", "sev3"]
    reason: str = Field(..., min_length=3, max_length=300)


class RunbookIn(BaseModel):
    query: str = Field(..., min_length=3, max_length=200)
    k: int = Field(3, ge=1, le=5)
