# ADR-005 — Hybrid retrieval over runbooks + docs, episodic memory with explicit policy

**Status:** accepted · **Criteria:** C6, C12

**Retrieval choice (measured).** On 38 labelled operational questions (evals/retrieval_queries.jsonl):

| method | recall@1 | recall@3 | recall@5 | MRR |
|---|---|---|---|---|
| BM25 | 0.632 | 0.829 | 0.934 | 0.808 |
| dense (bge-small-en-v1.5) | 0.789 | 0.947 | 0.961 | 0.930 |
| **hybrid (RRF)** | **0.803** | 0.934 | **0.974** | **0.930** |

Hybrid wins recall@1 and recall@5 (exact flag names like `valkeyMemoryPressure` favour BM25, paraphrases
favour dense). Reproduce: `python evals/retrieval_eval.py`.

**Sources are cited**: every passage carries a `doc_id`; the diagnosis must cite doc ids and the reporter
flags citations that do not exist (`unsupported_citation` hallucination flag).

**Provenance.** `knowledge/MANIFEST.sha256` (SHA-256 per file). Unlisted or modified documents are
`untrusted`: labelled, scanned for instruction-like text (quarantined if found), never a basis for action.

**Episodic memory** (opspilot/memory.py): write only verified outcomes with confidence ≥ 0.7 that pass the
injection scan; de-duplicate by root-cause signature; TTL 30 days refreshed on reuse; max 100 per user;
every query scoped by `user_id` (per-user isolation, tested in tests/test_safety.py).
