# RB-006 Ad service problems
- `adFailure`: GetAds fails about 1 in 10 calls (error rate ~10% on ad). Low business impact (ads are optional on the page). Fix: disable_feature_flag(adFailure). Severity sev3.
- `adHighCpu`: CPU of the ad container is very high, GetAds latency rises. Fix: disable_feature_flag(adHighCpu).
- `adManualGc`: full manual GCs cause latency spikes / pauses in ad. Fix: disable_feature_flag(adManualGc).
Check get_resource_usage(ad) for CPU and get_service_health(ad) for latency.
