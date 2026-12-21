# RB-004 Memory leaks (email, recommendation)
Symptoms: container memory climbs steadily (memory_growth_mb_per_min clearly positive), memory_used_pct approaches the limit, latency rises, eventually OOM restarts.
- email: `emailMemoryLeak` flag pads every confirmation email body; memory grows with order volume. Note: the email service normally sits at a high but flat memory level, so judge the growth rate, not the absolute level.
- recommendation: `recommendationCacheFailure` makes the cache grow exponentially; roughly half of requests trigger growth; latency of ListRecommendations rises.
Remediation (two steps): 1) disable the flag (disable_feature_flag), 2) restart_service(<service>) to release the leaked memory — memory is not returned by turning the flag off alone. Restart is irreversible and always needs human approval.
