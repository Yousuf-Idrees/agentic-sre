# RB-003 Cart failures and Valkey memory pressure
Symptoms: cart `EmptyCart` / `AddItem` errors, frontend cart page failures, checkout errors that originate in cart.
Causes and fixes:
- `cartFailure` flag active: a percentage of EmptyCart calls go to a failing store. Fix: disable_feature_flag(cartFailure).
- `valkeyMemoryPressure` flag active: Valkey maxmemory is set below usage with noeviction, writes fail with "OOM command not allowed". Fix: disable_feature_flag(valkeyMemoryPressure) — turning it off restores maxmemory. Never restart valkey-cart (data store, not allowed).
- `failedReadinessProbe`: only meaningful on Kubernetes; on Docker it changes nothing user-visible. Disable it but expect no symptom change.
Checks: get_error_logs(cart) (look for OOM), get_service_health(cart), get_recent_changes.
