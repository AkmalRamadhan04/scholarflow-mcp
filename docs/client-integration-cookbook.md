# Client Integration Cookbook (`scholarflow-mcp v0.3.2`)

Run `scholarflow-mcp` (15 deterministic reproducibility tools + 1 opt-in multi-agent triage tool) across any Model Context Protocol (MCP) client without manual virtual-environment setup using `uvx`.

---

## 1. Zero-Install `uvx` Client Configs

### Claude Desktop (`claude_desktop_config.json`), Cursor (`.cursor/mcp.json`), Windsurf, & Google Antigravity (`mcp_config.json`)

```json
{
  "mcpServers": {
    "scholarflow": {
      "command": "uvx",
      "args": ["scholarflow-mcp"],
      "env": {
        "SCHOLARFLOW_MAILTO": "researcher@university.edu"
      }
    }
  }
}
```

### Claude Code CLI

```bash
claude mcp add scholarflow -- uvx scholarflow-mcp
```

### Versions

`uvx` keeps using the version it downloaded first. Run `uvx scholarflow-mcp@latest` once to update. To keep one version for a whole review, use for example `scholarflow-mcp@0.3.2` in the configuration.

---

## 2. Optional Environment Variables & Per-Host Isolation

Every core workspace, deduplication, Excel DataValidation, blinded human reliability, figure generation, manuscript sync, and 4-way audit tool runs **100% offline with zero API keys**. Optional keys unlock external scholarly APIs with strict per-host header isolation:

| Environment Variable | Used By | Purpose |
| :--- | :--- | :--- |
| `SCHOLARFLOW_MAILTO` | `discovery.py`, `bibliography.py` | Polite-pool `mailto` for OpenAlex & Crossref |
| `SCISPACE_API_KEY` | `search_scholarly_literature` | Optional SciSpace API v1 federated discovery |
| `SEMANTIC_SCHOLAR_API_KEY` | `discovery.py`, `bibliography.py` | Higher-rate Semantic Scholar Graph API access |
| `JINA_API_KEY` / `TABSTACK_API_KEY` | `fetch_open_access_pdfs` | Optional publisher landing-page OA PDF link extraction (strictly refuses CAPTCHAs) |
| `VOYAGE_API_KEY` / `COHERE_API_KEY` | `ingest_and_deduplicate_exports` | Optional semantic title near-duplicate detection (`detect_near_duplicates=True`) |
| `ADAPTION_API_KEY` | `run_multi_agent_blinded_screening` | Opt-in Stage 1c multi-agent triage (`allow_external_api=True` required) |
| `ADAPTION_BASE_URL` | `run_multi_agent_blinded_screening` | OpenAI-compatible HTTPS base URL (defaults to `https://api.prod.adaptionlabs.ai/api/v1`) |

---

## 3. End-to-End Reproducible SLR Recipe (Stages 0 → 8)

1. **Stage 0 (`init_research_project` + optional `search_scholarly_literature`):** Scaffold bilingual (`en` or `id`) folders, `scholarflow.yaml`, and federated database exports.
2. **Stage 1a (`ingest_and_deduplicate_exports`):** Deduplicate CSV/RIS/BibTeX across 5 SPAR-4-SLR pathways.
3. **Stage 1c (Optional `run_multi_agent_blinded_screening`):** With researcher consent (`allow_external_api=True`), run blinded multi-agent triage (`Coder_A` ⊥ `Coder_B` + `Adjudicator`), then **review `human_review_queue`** to confirm every provisional exclusion before Stage 1b. Screen large sets in batches, see section 4.
4. **Stage 1b (`reconcile_flow_counts`):** Lock verified 5-pathway flow conservation equations. The count column of the Flow sheet needs whole numbers: a formula there is refused, because the tool cannot calculate it.
5. **Stage 2 (`fetch_open_access_pdfs` + `build_manual_download_queue`):** Retrieve legal OA PDFs and build clickable manual download sheets.
6. **Stage 3 & 4 (`route_corpus_files` + `configure_extraction_matrix`):** Route verified PDFs (`PyMuPDF`), create 1-to-1 reading notes, and populate closed-taxonomy ADO–TCM Excel matrices. A core PDF is saved with its study code in front (`S01_...`), also when you choose a `target_filename`, because the audit links files to studies by that code.
7. **Stage 5 (`export_blinded_coder_workbook` + `compute_interrater_reliability`):** Export zero-leakage **human** co-coder workbooks and compute publication-grade human Cohen's $\kappa$ & PABAK.
8. **Stage 6–8 (`verify_and_export_bibliography` → `sync_manuscript_snapshot` → `run_four_way_integrity_audit`):** Export clean `.bib`/`.ris`, build 300 DPI figures + synchronized DOCX/MD, and verify `25/25` deterministic 4-way checks (`PASS`). A reference counts as cited when its author, or the initials of an organisation ("WHO"), stands with its year in one sentence. The check names every reference it did not find; look those up in the text before you change anything.

---

## 4. Screening Large Sets in Batches (Stage 1c)

`run_multi_agent_blinded_screening` screens one record after another and returns when all are done. A record takes about 7 seconds on average. About 1 in 20 needs the Adjudicator, which adds 20 to 75 seconds, and a used-up quota adds a wait of up to a minute. (Measured in December 2026 with the default provider, Adaption, which allowed 25 requests per minute. Other providers differ.)

| Your client | Records per call |
| :--- | :--- |
| Stops a tool call after 60 seconds, the default in the official MCP TypeScript SDK | 5 |
| Allows long calls, such as Claude Code | up to 100 (about 12 minutes) |

- **Pass `project_dir`.** Each call saves its own report in `04_Tools` (`multi_agent_screening_report.json`, then `_2`, `_3`, ...). The server finishes the batch and saves the report even if the client has stopped waiting, so look there before sending a batch again.
- **Send `rerun_record_ids` again.** These records got no verdict because a model call failed; `next_step` says why and what to change. They do not have to be read by hand yet.
- **Keep the other queued records for the researcher.** A disagreement between the two coders is never in `rerun_record_ids`, because a second run could hide it.
- **Take totals from `combined`.** The counts and agreement values of a call cover that call only. With `project_dir`, the result also has `combined`: the totals of all saved runs with the same models, questions and criteria, also written to `multi_agent_screening_combined.json`. That file is rebuilt after every run, so do not edit it.
- **Keep criteria and record IDs the same in all batches.** Runs with other wording are not mixed in. While records are found only in such runs, `warning` starts with `INCOMPLETE TOTALS`, and `combined.left_out_record_ids` lists them. Do not use the totals for `reconcile_flow_counts` or a manuscript until the whole set has been screened with one set of criteria.
- **Give every record its own `record_id`.** Without one, the tool makes an `AUTO-...` ID from the DOI, or else from title, year, authors, venue and abstract. Send those fields unchanged when you screen the record again.
- **The first verdict on a record counts.** Screening it again only fills in a verdict that was missing. `combined.repeated_record_ids` lists records that were screened again without need.
