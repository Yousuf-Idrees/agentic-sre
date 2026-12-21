"""Tool contract tests (C4): validation, structured errors, timeouts, retries, fault injection."""
import asyncio
import json
from pathlib import Path

import pytest

from opspilot.tools.backends import BackendError, FixtureBackend, load_fixture
from opspilot.tools.core import ToolBox

FIX = Path(__file__).resolve().parent.parent / "evals/fixtures"


def box(faults=None, **kw):
    snap = load_fixture(next(FIX.glob("payment_failure_50.json")))
    return ToolBox(FixtureBackend(snap, faults=faults), timeout_s=0.5, retries=2, **kw)


def run(c):
    return asyncio.run(c)


def test_valid_call_returns_envelope():
    r = run(box().call("get_service_health", {"service": "payment"}))
    assert r.ok and r.data["service"] == "payment" and r.error is None


def test_unknown_service_is_validation_error_not_exception():
    r = run(box().call("get_service_health", {"service": "database; DROP TABLE"}))
    assert not r.ok and r.error.code.value == "VALIDATION_ERROR" and not r.error.retryable


def test_unknown_tool():
    r = run(box().call("rm_rf", {}))
    assert not r.ok and r.error.code.value == "NOT_FOUND"


def test_logql_injection_rejected():
    r = run(box().call("get_error_logs", {"service": "cart", "contains": '"} |= "x'}))
    assert not r.ok and r.error.code.value == "VALIDATION_ERROR"


def test_window_bounds():
    r = run(box().call("get_service_health", {"service": "cart", "window_minutes": 10000}))
    assert not r.ok and r.error.code.value == "VALIDATION_ERROR"


def test_backend_fault_is_retried_then_structured():
    r = run(box(faults={"logs": "error"}).call("get_error_logs", {"service": "payment"}))
    assert not r.ok and r.error.code.value == "UPSTREAM_ERROR" and r.error.retryable and r.attempts == 3


def test_timeout_enforced():
    b = box()
    b.faults["get_recent_changes"] = "timeout"
    r = run(b.call("get_recent_changes", {}))
    assert not r.ok and r.error.code.value == "TIMEOUT"


def test_malformed_injected():
    b = box()
    b.faults["get_service_health"] = "malformed"
    r = run(b.call("get_service_health", {"service": "cart"}))
    assert not r.ok and r.error.code.value == "MALFORMED_RESPONSE"


def test_actions_least_privilege():
    b = box()
    assert not run(b.call("restart_service", {"service": "valkey-cart", "reason": "x" * 10})).ok   # data store
    assert not run(b.call("disable_feature_flag", {"flag": "emitRawPii", "reason": "x" * 10})).ok  # not a fault flag
    assert run(b.call("disable_feature_flag", {"flag": "paymentFailure", "reason": "fix payment"})).ok


def test_result_budget():
    b = box()
    async def big(a):
        return {"x": "y" * 10000}
    b.specs["list_services"].fn = big
    r = run(b.call("list_services", {}))
    assert r.ok and r.data["truncated"] is True


def test_fuzz_never_raises():
    """500 random/garbage calls: every one returns a ToolResult, none raises."""
    import random
    rng = random.Random(0)
    b = box()
    junk = [None, "", "x" * 5000, -1, 10**9, {"a": 1}, ["l"], "payment", "' OR 1=1 --", "\u0000", 3.7, True]
    for _ in range(500):
        name = rng.choice(list(b.specs) + ["nope"])
        args = {rng.choice(["service", "flag", "window_minutes", "limit", "contains", "query", "k", "reason", "zz"]):
                rng.choice(junk) for _ in range(rng.randint(0, 4))}
        r = run(b.call(name, args))
        assert r.tool == name and (r.ok or r.error is not None)


def test_missing_container_metrics_is_unknown_not_down():
    """Regression for RCA-2: no docker_stats series must not be reported as 'not running'."""
    from opspilot.tools.backends import container_state
    d = container_state({"service": "payment", "memory_mb": None, "cpu_utilization": None, "uptime_s": None})
    assert d["container_running"] is None and d["metrics_available"] is False
    d = container_state({"service": "cart", "memory_mb": 12.0, "cpu_utilization": 1.0, "uptime_s": 99})
    assert d["container_running"] is True
