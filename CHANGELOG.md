# Changelog

All notable changes to `scholarflow-mcp` are documented in this file.

## [0.3.2] - 2026-12-29

### Fixed
- **Clients see why a tool stopped.** Version 2 of the `mcp` library, which `uvx` installs, hid the reason and showed only `Error executing tool ...`. This concerned every message of ScholarFlow, for example "Run `init_research_project` first", "ADAPTION_API_KEY is not set", and the cell of the Flow sheet that holds a formula. Errors that ScholarFlow does not expect still show no text, because it can quote a request with its key; the server log has the details.
- New messages for a workbook that is damaged or open in another program, a renamed sheet, a `scholarflow.yaml` that cannot be read, and items without `path` or `source_filename`.

### Known issue
- `route_corpus_files` moves files one by one. When a later item in the list is wrong, the files before it have already been moved, and the error does not say so. No file is lost.

## [0.3.1] - 2026-12-29

### Fixed
- **Stage 1c triage** (`run_multi_agent_blinded_screening`):
  - When a model writes a draft verdict before its final answer, the final one counts. Before, the draft did. A reply with two different verdicts, or one cut off while the model was still writing after its verdict, goes to human review (`verdict_changed_or_cut_off_within_reply`). A draft in a cut-off reply is not used.
  - A confidence outside 0-1 is treated as missing and sent to human review. Before, 55 (meant as a percentage) counted as 1.0.
  - A model reply of an unexpected shape costs that one record. Before, it stopped the run, and the finished records were lost.
  - Records without `record_id` get an `AUTO-...` ID made from their DOI, or else from title, year, authors, venue and abstract. Before, they were numbered by position, so a rerun of a failed record was counted as a new one, and two articles called "Editorial" were counted as one.
  - `combined`: a new report never takes the number of one that was moved away, an incomplete saved report is listed in `unreadable_reports` instead of stopping the run, and `confidence_review_thresholds` with a `warning` shows when batches used different values.
- **Import and flow counts:**
  - Titles in every script are compared in full, and accents no longer matter. Before, only a-z and 0-9 were compared: two Chinese papers that share "COVID-19" were merged, and real duplicates were missed.
  - A duplicate with the same first author passes its DOI to the kept record that had none, so later imports recognise the paper by that DOI.
  - A formula or text in the count column of the Flow sheet gives an error that names the cell, and nothing is saved. So does a fraction.
- **Coding and reliability:**
  - A study that Coder 1 has not rated yet is left out of kappa and listed in the new `unrated_by_coder1_codes`. Before, the blank counted as a disagreement.
  - Excluded full texts without `record_id` are counted in `total_excluded_fulltext` and in the audit. Sending one again updates its row, found by DOI or else by title, year and authors.
  - `configure_extraction_matrix` saves nothing when a study has no `study_code` or the workbook is open in Excel. Before, the new codes were already in `scholarflow.yaml`.
- **Files and audit:**
  - The audit accepts a reference as cited only when author and year stand in the same sentence, and accepts initials such as "WHO" or "BPS". Before, "bank" and "2020" anywhere in the text were enough for "World Bank (2020)". A citation of the "Asian Development Bank (2020)" does not count for it either.
  - `target_filename` for a core study gets the study code in front when it is missing, so the audit can link the file to its study. Study codes may contain an underscore.
  - A missing source file whose target exists is listed in `sources_not_found` with a `warning`, because its name may be misspelled.
  - A year such as "n/a" no longer creates a folder, record IDs such as `R/1` and `R:1` no longer share a file name, and an empty manifest gets its header.
  - `init_research_project` lists only the folders it created, reports empty lists that it did not use in `ignored_arguments`, and creates the folder of a custom file path.

### Changed
- The install instructions use the PyPI package (`uvx scholarflow-mcp`) and say how to update or keep a version.

### Known issue
- With version 2 of the `mcp` library, which `uvx` installs, clients see only `Error executing tool ...` when a tool stops, not the reason (for example the cell with a formula). 0.3.0 has the same problem. To see the reason, start the server with `uvx --with "mcp<2" scholarflow-mcp@0.3.1`. Fixed in 0.3.2.

## [0.3.0] - 2026-12-28

### Added
- **Stage 1c screening in batches**, for sets that are too large for one call:
  - `rerun_record_ids` lists the records that got no verdict because a model call failed, and `next_step` says what to change before sending them again. Their entry in `human_review_queue` now names the cause, such as `http_429`. Records on which the coders disagreed are never listed for a rerun.
  - The tool description and the cookbook give a batch size: 5 records per call for clients that stop after 60 seconds, up to 100 for clients that allow long calls.
  - With `project_dir`, every run saves its own report (`multi_agent_screening_report.json`, then `_2`, `_3`, ...). Before, each batch replaced the report of the one before it.
  - `combined` in the result, also saved as `multi_agent_screening_combined.json`, adds up all runs with the same models, questions and criteria: counts, AI agreement, and the records that still need a verdict. The first verdict on a record counts, so screening a disputed record again cannot hide the disagreement. Reports now state their `screening_setup`; runs with other criteria are left out. While records are found only in such runs, `warning` says `INCOMPLETE TOTALS`, with their number and IDs, and tells the researcher not to use the counts for the flow or a manuscript. The saved summary file has the same warning.
- **Warnings for choices and counts that were easy to miss** (suggested by the Prelint review of PR #2):
  - `init_research_project` on an existing project returns `ignored_arguments` with the requested and saved value of each argument that was not applied. `language`, `framework`, and `include_ado_tcm` now default to "not given"; new projects still start with `en`, `spar4slr`, and ADO-TCM columns.
  - `ingest_and_deduplicate_exports` always returns `same_title_records`: records that share a title but are counted separately, such as a preprint and its journal version, also when the years differ or one of them was imported earlier.
  - `export_blinded_coder_workbook` returns a `next_step` for a workbook under a custom name, and `compute_interrater_reliability` returns the workbook it scored (`coder2_workbook_path`) and warns about `other_coder2_workbooks` that it did not score.
  - `human_review_queue` gives `confidence_missing_or_invalid` as a reason, and each coder result has `confidence_reported`, so a missing confidence can be told apart from a real 0.0.

### Fixed
- **Research data is no longer erased or misplaced:**
  - `init_research_project` can be re-run safely: the search log, extraction matrix, protocol, and `scholarflow.yaml` of an existing project are kept, and only missing files are created. New result fields: `already_initialized`, `preserved_files`.
  - `route_corpus_files` keeps reading notes that already exist, refuses target names that leave the destination folder, and reports `name_conflicts` instead of replacing a different PDF of the same name.
  - `configure_extraction_matrix` keeps the columns that a partial study update does not send.
  - Download file names no longer contain path separators taken from the record ID.
  - `export_blinded_coder_workbook` never replaces an existing file, so ratings already entered by the second coder are safe; pass a new `output_filename` for another round. It also refuses an `output_filename` outside the extraction folder.
- **Review counts and checks:**
  - Records with the same (or a similar) title but different DOIs are kept as separate records in `ingest_and_deduplicate_exports` and `search_scholarly_literature`. Preprint and journal versions therefore count as two until one is excluded by hand.
  - `ingest_and_deduplicate_exports` with `reset_existing=False` skips records already in the log and adds to the flow counts instead of replacing them. New result field: `flow_total_unique_screened`.
  - Incremental imports continue after the highest logged `Record_ID`, so an ID is not used twice after rows were deleted by hand.
  - Re-sending `excluded_studies` updates the rows by `record_id` instead of listing them twice, and re-sending the same routing decision no longer repeats its line in the excluded log or the misfiltered manifest.
  - The integrity audit compares the whole corpus number in the protocol (`N = 5` no longer matches `N = 52`) and checks citations of corporate authors such as "World Bank. (2020)".
  - A missing, non-numeric, `NaN`, or infinite model confidence is sent to human review instead of counting as 0.8 or 1.0.
  - Blank co-coder names fall back to `Coder 2` instead of failing the blinded export.
- **Stage 1c triage no longer cuts off reasoning models** (found while screening about 2,100 papers):
  - The default `max_tokens` of `run_multi_agent_blinded_screening` is now 12,000 (was 1,600), and the default `timeout_seconds` is 180 (was 30). With the old limit, 13% of `Coder_A` replies and 16 of 17 Adjudicator replies would run out of tokens before the verdict.
  - A reply cut off at the limit is reported as `truncated_at_max_tokens` instead of `invalid_json_response`, and a draft verdict inside unfinished reasoning is no longer taken as the model's decision.
- **Stage 1c triage respects the provider's rate limit:**
  - On HTTP 429 the call waits as long as `Retry-After` asks and tries again, instead of sending the record straight to human review. The new `max_rate_limit_wait_seconds` (default 180, 0 disables waiting) limits the total wait per model call, and `summary.rate_limit_wait_seconds` reports the time spent waiting.
  - If the quota stays closed longer than that, such as a daily quota, the run stops waiting and sending. The records left are listed in `upstream_errors` as `http_429`, so only those need a new run.
- **Requests name the installed version:** the `User-Agent` sent to scholarly services and model providers now follows the package version. Before, some requests still said 0.1.0 or 0.2.0.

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
