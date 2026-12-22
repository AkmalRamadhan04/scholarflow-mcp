# Changelog

All notable changes to `scholarflow-mcp` are documented in this file.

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
