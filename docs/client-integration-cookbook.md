# Client Integration Cookbook (`scholarflow-mcp v0.2.1`)

Run `scholarflow-mcp` (15 deterministic reproducibility tools + 1 opt-in multi-agent triage tool) across any Model Context Protocol (MCP) client without manual virtual-environment setup using `uvx`.

---

## 1. Zero-Install `uvx` Client Configs

### Claude Desktop (`claude_desktop_config.json`), Cursor (`.cursor/mcp.json`), Windsurf, & Google Antigravity (`mcp_config.json`)

```json
{
  "mcpServers": {
    "scholarflow": {
      "command": "uvx",
      "args": [
        "--from",
        "git+https://github.com/AkmalRamadhan04/scholarflow-mcp",
        "scholarflow-mcp"
      ],
      "env": {
        "SCHOLARFLOW_MAILTO": "researcher@university.edu"
      }
    }
  }
}
```

### Claude Code CLI

```bash
claude mcp add scholarflow -- uvx --from git+https://github.com/AkmalRamadhan04/scholarflow-mcp scholarflow-mcp
```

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
3. **Stage 1c (Optional `run_multi_agent_blinded_screening`):** With researcher consent (`allow_external_api=True`), run blinded multi-agent triage (`Coder_A` ⊥ `Coder_B` + `Adjudicator`), then **review `human_review_queue`** to confirm every provisional exclusion before Stage 1b. Large sets take time: Adaption allows 25 requests per minute, and each record needs two or three. The tool waits when the quota is used up; records that still got no answer are in `upstream_errors` with the reason `http_429` or `truncated_at_max_tokens`, so send only those again.
4. **Stage 1b (`reconcile_flow_counts`):** Lock verified 5-pathway flow conservation equations.
5. **Stage 2 (`fetch_open_access_pdfs` + `build_manual_download_queue`):** Retrieve legal OA PDFs and build clickable manual download sheets.
6. **Stage 3 & 4 (`route_corpus_files` + `configure_extraction_matrix`):** Route verified PDFs (`PyMuPDF`), create 1-to-1 reading notes, and populate closed-taxonomy ADO–TCM Excel matrices.
7. **Stage 5 (`export_blinded_coder_workbook` + `compute_interrater_reliability`):** Export zero-leakage **human** co-coder workbooks and compute publication-grade human Cohen's $\kappa$ & PABAK.
8. **Stage 6–8 (`verify_and_export_bibliography` → `sync_manuscript_snapshot` → `run_four_way_integrity_audit`):** Export clean `.bib`/`.ris`, build 300 DPI figures + synchronized DOCX/MD, and verify `25/25` deterministic 4-way checks (`PASS`).
