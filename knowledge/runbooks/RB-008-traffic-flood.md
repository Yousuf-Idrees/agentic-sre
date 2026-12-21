# RB-008 Homepage traffic flood
Symptoms: frontend and frontend-proxy request rate jumps several times above normal; latency may rise; errors usually stay low.
Cause in this environment: `loadGeneratorFloodHomepage` makes the load generator flood the homepage. Fix: disable_feature_flag(loadGeneratorFloodHomepage). In production this would be rate limiting / WAF, which is outside OpsPilot's allowed actions -> escalate if no flag explains it.
