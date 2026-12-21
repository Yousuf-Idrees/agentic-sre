# RB-005 Product catalog errors and DB lock contention
- `productCatalogFailure`: GetProduct fails only for product id OLJCESPC7Z; overall error rate is small but constant, frontend product page errors for that product. Fix: disable_feature_flag(productCatalogFailure).
- `productCatalogLockContention`: an ACCESS EXCLUSIVE lock on catalog.products blocks queries; product-catalog latency spikes (p95 seconds), timeouts upstream in frontend, recommendation and checkout. Fix: disable_feature_flag(productCatalogLockContention). Do not restart astronomy-db.
Checks: get_service_health(product-catalog) p95 and errors; search_traces(product-catalog, min_duration_ms=1000) for lock waits.
