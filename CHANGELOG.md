# Changelog

All notable changes to `scholarflow-mcp` are documented in this file.

## [0.2.1] - 2026-12-22

### Added
- **Stage 1c Opt-In Multi-Agent Blinded Title/Abstract Triage (`run_multi_agent_blinded_screening`, Tool #16):** Coordinates 3 role-isolated agents across OpenAI-compatible HTTPS endpoints (`ADAPTION_BASE_URL`, defaulting to Adaption hosted models `qwen-SEA-LION-v5-397b-a17b-plus`, 100%-blinded `deepseek-v4.1-flash-1017`, and `glm-5.3-flash` Adjudicator strictly on disagreements) with `<UNTRUSTED_STUDY_RECORD>` sandboxing and per-host Zero-Secret header isolation.
- **Methodological & Privacy Guardrails (hardened via Prelint PR #1 spec-drift review):**
  - Requires explicit `allow_external_api=True` consent before transmitting candidate titles/abstracts to external LLMs (`deterministic: False`).
  - Eliminates silent keyword fallback: missing `ADAPTION_API_KEY` fails closed, and upstream HTTP errors route records directly to `NEEDS_HUMAN_REVIEW` in `human_review_queue` (`mode="lexical_preview"` available as an explicit domain-agnostic offline preview).
  - Labels inter-model agreement explicitly as `ai_inter_model_agreement` (`is_human_interrater_reliability: False`) so AI triage agreement is never conflated with Stage 5a/5b blinded human co-coder reliability, and provides `flow_reconciliation_handoff` for Stage 1b (`reconcile_flow_counts`).
- **Documentation & Guides:** Synchronized all specs (`README.md`, `README.id.md`, `docs/architecture.md`, `docs/workflow-comparison.md`, `skills/scholarflow/SKILL.md`) to 16 tools and added `docs/multi-agent-adaption-benchmark.md` + `docs/client-integration-cookbook.md`.

## [0.2.0] - 2026-12-22

### Added
- **Federated Scholarly Discovery Tool (`search_scholarly_literature`):** Queries OpenAlex Works API, Crossref REST API, optional SciSpace API v1 (`SCISPACE_API_KEY` + `SCISPACE_VERSION`), and optional Semantic Scholar Graph API (`SEMANTIC_SCHOLAR_API_KEY`) with deterministic DOI/title deduplication and direct SPAR-4-SLR CSV export for `ingest_and_deduplicate_exports`.
- **Hybrid OA PDF Link Extraction (`acquisition.py`):** Optional Jina Reader (`r.jina.ai`) and Tabstack Markdown link extraction on publisher landing pages with strict anti-CAPTCHA / Cloudflare challenge refusal (`cf-mitigated` / Turnstile markers) and PyMuPDF PDF structural verification.
- **Semantic Title Deduplication (`records.py`):** Optional Voyage AI (`voyage-3-lite`) and Cohere (`embed-v4.0`) semantic embedding deduplication fallback alongside deterministic lexical similarity.
- **Multi-Provider DOI Verification (`bibliography.py`):** Cascading Crossref → OpenAlex → Semantic Scholar DOI verification with polite `mailto` User-Agent construction and bounded `Retry-After` backoff.
- **Security & Header Isolation Suite (`tests/test_enrichment_and_hardening.py`, `tests/test_federated_discovery.py`):** Mocked-HTTP test coverage verifying strict per-host credential isolation and zero secret leakage across returned payloads and logs.

## [0.1.0] - 2026-12-06

### Added
- Initial public release of `scholarflow-mcp` (14 deterministic FastMCP tools, 3 resources, 3 guided prompts, EN/ID workspace presets, 5-pathway SPAR-4-SLR / PRISMA 2020 flow accounting, blinded Coder 2 reliability workbooks, 300 DPI chart generation, and 25-check 4-way integrity audit) plus portable Agent Skill bundle (`skills/scholarflow/`).
