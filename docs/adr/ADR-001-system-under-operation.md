# ADR-001 — Operate a real microservice system (OpenTelemetry Astronomy Shop) instead of a mock

**Status:** accepted · **Criteria:** C1, C9, C10

**Context.** An ops agent is only credible if its tools read real telemetry from a real system that
really breaks. Mock APIs would make every eval number meaningless.

**Decision.** Vendor the official OpenTelemetry Astronomy Shop 3.2.0 (Apache-2.0, ~15 services in Go,
Java, .NET, Node, Python, Rust…) in `shop/`, pinned by image tag. Faults are injected with the shop's
own `flagd` fault flags (paymentFailure, emailMemoryLeak, productCatalogLockContention, …) and by
stopping containers.

**Consequences.** + Real traces/metrics/logs, real failure modes, ground truth known by construction.
− ~3–4 GB RAM; we trimmed the browser load generator and the docs container to fit a 16 GB laptop.
