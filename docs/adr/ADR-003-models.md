# ADR-003 — Model choice: Gemini 3.5 Flash-Lite in production, measured against alternatives

**Status:** accepted · **Criteria:** C2

**Constraint.** $0 budget → free tiers only. Measured free-tier limits (Google AI Studio rate-limit page,
21 Dec 2026): Gemini 3.5 Flash-Lite 15 RPM / 500 RPD; Gemini 3.1 Flash-Lite 15 RPM / 500 RPD;
Gemini 3.6/3.8 Flash 5 RPM / 20 RPD; Groq gpt-oss-120b / gpt-oss-20b / qwen3.8-27b 100 RPD, 8K TPM.

**Decision.** Production model = `gemini-3.5-flash-lite` (enough daily quota to run the 5-runs-per-case
eval suite and the demo; good tool-calling). Alternatives are compared on our own held-out evals for
quality, latency and list-price cost per task (docs/RESULTS.md §C2). All models are reached through one
OpenAI-compatible client (`opspilot/llm.py`) so switching is a config change (`release.yaml`).

**Cost per task** is reported as *list-price equivalent* (tokens × the provider's published paid price)
because the free tier itself costs $0.

**List prices used for cost-per-task (USD per 1M tokens, input / output, as published Dec 2026).**
| model | price | source |
|---|---|---|
| gemini-3.5-flash-lite | 0.30 / 2.50 | ai.google.dev pricing (also listed by Vercel AI Gateway, OpenRouter) |
| gemini-3.1-flash-lite | 0.25 / 1.50 | ai.google.dev pricing; Google DeepMind Flash-Lite model page |
| gemini-3.8-flash | 0.75 / 3.75 | Google Cloud pricing (introductory price through 31 Dec 2026) |
| openai/gpt-oss-120b (Groq) | 0.33 / 0.71 | Groq pricing page, raised on 1 Dec 2026 (tracked by PricingSaaS) |
| openai/gpt-oss-20b (Groq) | 0.17 / 0.36 | same |
| qwen/qwen3.8-27b (Groq, preview) | 0.80 / 4.00 | Groq models docs |
