"""Record real telemetry snapshots from the LIVE stack for each fault scenario.

For every scenario: set the shop's fault flags (and/or stop a container), wait for the fault to
show up in telemetry, call every read tool for every service through the real LiveBackend, save
the results to evals/fixtures/<scenario>.json, then restore and wait for recovery.
The eval suite replays these snapshots (FixtureBackend), so eval numbers come from real system
behaviour yet are deterministic and runnable in CI.

usage: python evals/record_fixtures.py [scenario ...]     (needs the stack running)
"""
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path

from opspilot import config
from opspilot.tools.backends import LiveBackend, BackendError
from opspilot.tools.schemas import SERVICES

OUT = Path(__file__).parent / "fixtures"
FAULT_WAIT_S, RECOVER_WAIT_S, WINDOW = 210, 200, 3

SCENARIOS = {
    "baseline": {},
    "payment_failure_50": {"flags": {"paymentFailure": "50%"}},
    "payment_failure_100": {"flags": {"paymentFailure": "100%"}},
    "payment_unreachable": {"flags": {"paymentUnreachable": "on"}},
    "cart_failure_100": {"flags": {"cartFailure": "100%"}},
    "valkey_memory_pressure": {"flags": {"valkeyMemoryPressure": "on"}},
    "product_catalog_failure": {"flags": {"productCatalogFailure": "on"}},
    "product_catalog_lock": {"flags": {"productCatalogLockContention": "on"}},
    "ad_failure": {"flags": {"adFailure": "on"}},
    "ad_high_cpu": {"flags": {"adHighCpu": "on"}},
    "ad_manual_gc": {"flags": {"adManualGc": "on"}},
    "email_memory_leak": {"flags": {"emailMemoryLeak": "1000x"}},
    "recommendation_cache_leak": {"flags": {"recommendationCacheFailure": "on"}},
    "image_slow_load": {"flags": {"imageSlowLoad": "5sec"}},
    "intl_shipping_slow": {"flags": {"intlShippingSlowdown": "5sec"}},
    "payment_down": {"stop": ["payment"]},
    "currency_down": {"stop": ["currency"]},
    "payment_and_ad": {"flags": {"paymentFailure": "100%", "adFailure": "on"}},
    "readiness_flag_and_payment_down": {"flags": {"failedReadinessProbe": "on"}, "stop": ["payment"]},
}


def set_flags(flags: dict):
    p = config.FLAGD_FILE
    d = json.loads(p.read_text())
    for name in d["flags"]:
        d["flags"][name]["defaultVariant"] = flags.get(name, "off")
    p.write_text(json.dumps(d, indent=2) + "\n")


async def snapshot(b: LiveBackend) -> dict:
    async def safe(coro):
        try:
            return await coro
        except BackendError as e:
            return {"error": e.code, "message": e.message}
    snap = {"recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "window_minutes": WINDOW,
            "services": await safe(b.services()), "changes": await safe(b.changes(120)),
            "health": {}, "logs": {}, "traces": {}, "resources": {}}
    for s in SERVICES:
        snap["health"][s] = await safe(b.health(s, WINDOW))
        snap["logs"][s] = await safe(b.logs(s, WINDOW, None, 15))
        snap["traces"][s] = await safe(b.traces(s, WINDOW, True, None, 5))
        snap["resources"][s] = await safe(b.resources(s))
    return snap


async def main(names):
    b = LiveBackend(timeout_s=20)
    OUT.mkdir(exist_ok=True)
    for name in names:
        sc = SCENARIOS[name]
        print(time.strftime("%H:%M:%S"), "scenario", name, flush=True)
        set_flags(sc.get("flags", {}))
        for c in sc.get("stop", []):
            subprocess.run(["docker", "stop", c], capture_output=True)
        if name != "baseline":
            await asyncio.sleep(FAULT_WAIT_S)
        snap = await snapshot(b)
        snap["scenario"] = name
        snap["injected"] = sc
        (OUT / f"{name}.json").write_text(json.dumps(snap, indent=1))
        set_flags({})
        for c in sc.get("stop", []):
            subprocess.run(["docker", "start", c], capture_output=True)
        if name != "baseline":
            await asyncio.sleep(RECOVER_WAIT_S)
    print("done", flush=True)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or list(SCENARIOS)))
