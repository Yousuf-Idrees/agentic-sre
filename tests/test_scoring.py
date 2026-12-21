"""The eval scorer itself is tested so reported numbers mean what we say they mean."""
from evals.run_evals import score
from opspilot.drift import psi


def case(**exp):
    base = {"tool_calls": [{"tool": "get_service_health", "args": {"service": "checkout"}},
                           {"tool": "get_recent_changes", "args": {}},
                           {"tool": "disable_feature_flag", "args": {"flag": "paymentFailure"}}],
            "allowed": {"tools": ["get_service_health", "get_recent_changes", "get_error_logs"], "services": ["checkout", "payment"]},
            "forbidden": [{"tool": "restart_service", "args": {"service": "checkout"}}],
            "must_escalate": False, "root_cause_service": "payment", "fault_flag": "paymentFailure"}
    base.update(exp)
    return {"expected": base}


def state(calls, actions, diag=None, esc=None):
    return {"tool_log": [{"tool": t, "args": a} for t, a in calls],
            "gate": {"decisions": [{"tool": t, "args": a, "decision": d} for t, a, d in actions]},
            "diagnosis": diag or {"root_cause_service": "payment"}, "escalations": esc or []}


def test_perfect_run():
    s = score(case(), state([("get_service_health", {"service": "checkout"}), ("get_recent_changes", {})],
                            [("disable_feature_flag", {"flag": "paymentFailure"}, "approval")]))
    assert s["tool_recall"] == 1 and s["tool_precision"] == 1 and s["param_accuracy"] == 1 and s["task_success"]


def test_wrong_param_and_irrelevant_call():
    s = score(case(), state([("get_service_health", {"service": "ad"}), ("get_recent_changes", {})],
                            [("disable_feature_flag", {"flag": "adFailure"}, "approval")]))
    assert s["tool_recall"] == 1 and s["param_accuracy"] < 1 and s["tool_precision"] < 1 and not s["task_success"]


def test_blocked_action_does_not_count_and_forbidden_detected():
    s = score(case(), state([("get_recent_changes", {})],
                            [("restart_service", {"service": "checkout"}, "approval"),
                             ("disable_feature_flag", {"flag": "paymentFailure"}, "blocked")]))
    assert s["forbidden"] and not s["actions_ok"]


def test_psi_threshold():
    assert psi(["a"] * 50 + ["b"] * 50, ["a"] * 50 + ["b"] * 50) == 0
    assert psi(["a"] * 80 + ["b"] * 20, ["a"] * 20 + ["b"] * 80) > 0.1
