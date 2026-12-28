"""FastMCP server exposing all 16 ScholarFlow tools, 3 resources, and 3 guided prompts."""

from __future__ import annotations

import functools
import json
import logging
from collections.abc import Callable
from typing import Any
from zipfile import BadZipFile

try:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover — compatibility fallback for mcp<2
    from mcp.server.fastmcp import FastMCP as MCPServer  # type: ignore[no-redef]
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore[assignment,no-redef]

from scholarflow_mcp.core import (
    acquisition,
    audit,
    bibliography,
    coding,
    corpus,
    discovery,
    records,
    reliability,
    scaffold,
    screening,
    sync_report,
)

mcp = MCPServer(
    "scholarflow-mcp",
    instructions=(
        "Unified Academic Research & Reproducible SLR MCP Server (15 deterministic reproducibility tools "
        "+ 1 opt-in stochastic multi-agent title/abstract triage tool = 16 tools). "
        "Provides deterministic tools for SPAR-4-SLR / PRISMA 2020 5-pathway reconciliation, "
        "opt-in blinded multi-agent triage with mandatory human review queues, "
        "legal OA PDF retrieval + clickable manual download queues, non-destructive corpus routing, "
        "closed-taxonomy ADO-TCM extraction matrices with Excel-safe dropdowns, 100%-blinded human "
        "second-coder exports & Cohen's Kappa/PABAK reliability, BibTeX/RIS verification, "
        "300 DPI data-driven figures/manuscript sync, and 4-way deterministic integrity auditing."
    ),
)


logger = logging.getLogger(__name__)


def _as_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _reason(exc: Exception) -> str | None:
    """Return what the client may read about an error, or None for a crash.

    ScholarFlow itself raises ValueError and OSError, with a text for the researcher. Other errors come from
    a library, and their text can hold a request with its key, so they stay in the server log.
    """
    if isinstance(exc, PermissionError):
        return f"{exc}. If the file is open in Excel or another program, close it and try again."
    if isinstance(exc, (ValueError, OSError)):
        return str(exc)
    if isinstance(exc, BadZipFile):
        return f"A workbook of this project cannot be read ({exc}). It is damaged or not an .xlsx file."
    if isinstance(exc, KeyError) and str(exc.args[0] if exc.args else "").startswith("Worksheet "):  # from openpyxl
        return f"{exc.args[0]} If the sheet was renamed, give it its old name again."
    return None


def _tool(function: Callable[..., str]) -> Callable[..., str]:
    """Register a tool whose errors reach the client with their reason.

    mcp 2 shows the text of a ToolError only; for any other error the client gets "Error executing tool ...".
    """

    @functools.wraps(function)
    def run(*args: Any, **kwargs: Any) -> str:
        try:
            return function(*args, **kwargs)
        except Exception as exc:
            reason = _reason(exc)
            if reason is None:
                raise
            logger.warning("%s stopped", function.__name__, exc_info=True)
            raise ToolError(reason) from exc

    mcp.tool()(run)
    return function


# =============================================================================
# 16 MCP TOOLS (15 DETERMINISTIC + 1 OPT-IN MULTI-AGENT TRIAGE AT STAGE 1c)
# =============================================================================


@_tool
def init_research_project(
    project_dir: str,
    project_title: str,
    authors: list[str] | None = None,
    language: str | None = None,
    framework: str | None = None,
    research_questions: list[str] | None = None,
    clusters: list[str] | None = None,
    method_codes: list[str] | None = None,
    exclusion_codes: list[str] | None = None,
    include_ado_tcm: bool | None = None,
) -> str:
    """Stage 0: Initialize a reproducible academic research or SLR workspace with EN/ID presets, Excel logs, and protocol. New projects default to language 'en' (or 'id'), framework 'spar4slr' (or 'prisma2020', 'empirical') and ADO-TCM columns. Safe to re-run: existing files and the saved configuration are kept, and `ignored_arguments` lists what was not applied."""
    return _as_json(
        scaffold.init_research_project(
            project_dir=project_dir,
            project_title=project_title,
            authors=authors,
            language=language,
            framework=framework,
            research_questions=research_questions,
            clusters=clusters,
            method_codes=method_codes,
            exclusion_codes=exclusion_codes,
            include_ado_tcm=include_ado_tcm,
        )
    )


@_tool
def search_scholarly_literature(
    query: str,
    limit_per_source: int = 10,
    year_from: int | None = None,
    use_openalex: bool = True,
    use_crossref: bool = True,
    use_scispace: bool | None = None,
    use_semantic_scholar: bool | None = None,
    project_dir: str | None = None,
    export_csv_path: str | None = None,
    timeout_seconds: float = 15.0,
) -> str:
    """Stage 0b: Federated scholarly search across OpenAlex, Crossref, SciSpace v1, & Semantic Scholar with DOI/title dedup and optional SPAR-4-SLR CSV export."""
    return _as_json(
        discovery.search_scholarly_literature(
            query=query,
            limit_per_source=limit_per_source,
            year_from=year_from,
            use_openalex=use_openalex,
            use_crossref=use_crossref,
            use_scispace=use_scispace,
            use_semantic_scholar=use_semantic_scholar,
            project_dir=project_dir,
            export_csv_path=export_csv_path,
            timeout_seconds=timeout_seconds,
        )
    )


@_tool
def ingest_and_deduplicate_exports(
    project_dir: str,
    export_files: list[dict[str, str]],
    reset_existing: bool = True,
) -> str:
    """Stage 1a: Parse CSV/RIS/BibTeX exports across 5 SPAR-4-SLR pathways, deduplicate by DOI/title, and update Search_Log.xlsx. Titles counted more than once (e.g., preprint and journal version) are listed in `same_title_records`."""
    return _as_json(
        records.ingest_and_deduplicate_exports(
            project_dir=project_dir,
            export_files=export_files,
            reset_existing=reset_existing,
        )
    )


@_tool
def reconcile_flow_counts(
    project_dir: str,
    counts_override: dict[str, int] | None = None,
) -> str:
    """Stage 1b: Update and verify strict 5-pathway SPAR-4-SLR / PRISMA 2020 flow accounting equations."""
    return _as_json(
        records.reconcile_flow_counts(
            project_dir=project_dir,
            counts_override=counts_override,
        )
    )


@_tool
def run_multi_agent_blinded_screening(
    candidates: list[dict[str, Any]],
    research_questions: list[str] | None = None,
    inclusion_criteria: list[str] | None = None,
    exclusion_codes: dict[str, str] | list[str] | None = None,
    mode: str = "adaption",
    allow_external_api: bool = False,
    coder_a_model: str = screening.DEFAULT_CODER_A_MODEL,
    coder_b_model: str = screening.DEFAULT_CODER_B_MODEL,
    adjudicator_model: str = screening.DEFAULT_ADJUDICATOR_MODEL,
    adjudicate_disagreements: bool = True,
    confidence_review_threshold: float = 0.80,
    project_dir: str | None = None,
    timeout_seconds: float = screening.DEFAULT_TIMEOUT_SECONDS,
    max_tokens: int = screening.DEFAULT_MAX_TOKENS,
    max_rate_limit_wait_seconds: float = screening.DEFAULT_MAX_RATE_LIMIT_WAIT_SECONDS,
) -> str:
    """Stage 1c (Opt-In Non-Deterministic AI Triage): Blinded multi-agent title/abstract triage over OpenAI-compatible HTTPS endpoints (default: Adaption SEA-LION v5 + DeepSeek V4.1 Flash + GLM-5.3 Flash) with explicit `allow_external_api=True` consent, `human_review_queue` for all exclusions, and AI-only agreement warning. Takes about 7 seconds per record: send at most 5 records per call if your client stops tool calls after 60 seconds, or up to 100 if it allows long calls, and pass `project_dir` so that every batch is saved and added up in `combined`. Records in `rerun_record_ids` got no verdict; send only those again."""
    return _as_json(
        screening.run_multi_agent_blinded_screening(
            candidates=candidates,
            research_questions=research_questions,
            inclusion_criteria=inclusion_criteria,
            exclusion_codes=exclusion_codes,
            mode=mode,
            allow_external_api=allow_external_api,
            coder_a_model=coder_a_model,
            coder_b_model=coder_b_model,
            adjudicator_model=adjudicator_model,
            adjudicate_disagreements=adjudicate_disagreements,
            confidence_review_threshold=confidence_review_threshold,
            project_dir=project_dir,
            timeout_seconds=timeout_seconds,
            max_tokens=max_tokens,
            max_rate_limit_wait_seconds=max_rate_limit_wait_seconds,
        )
    )


@_tool
def fetch_open_access_pdfs(
    project_dir: str,
    candidates: list[dict[str, str]],
    timeout_seconds: float = 15.0,
    use_jina_reader: bool | None = None,
    use_tabstack: bool | None = None,
) -> str:
    """Stage 2a: Legally retrieve OA PDFs via OpenAlex API & citation_pdf_url/OJS metadata (with optional Jina/Tabstack link extraction; strictly refuses CAPTCHAs; verifies via PyMuPDF)."""
    return _as_json(
        acquisition.fetch_open_access_pdfs(
            project_dir=project_dir,
            candidates=candidates,
            timeout_seconds=timeout_seconds,
            use_jina_reader=use_jina_reader,
            use_tabstack=use_tabstack,
        )
    )


@_tool
def build_manual_download_queue(
    project_dir: str,
    queue_items: list[dict[str, str]] | None = None,
) -> str:
    """Stage 2b: Build a prioritized manual download queue with clickable hyperlinks in Search_Log.xlsx."""
    return _as_json(
        acquisition.build_manual_download_queue(
            project_dir=project_dir,
            queue_items=queue_items,
        )
    )


@_tool
def route_corpus_files(
    project_dir: str,
    decisions: list[dict[str, Any]],
) -> str:
    """Stage 3: Non-destructively route files into core/excluded/background/misfiltered (+ manifest), verify PDF readability, and generate 1-to-1 reading notes."""
    return _as_json(
        corpus.route_corpus_files(
            project_dir=project_dir,
            decisions=decisions,
        )
    )


@_tool
def configure_extraction_matrix(
    project_dir: str,
    clusters: list[str] | None = None,
    method_codes: list[str] | None = None,
    exclusion_codes: list[str] | None = None,
    studies: list[dict[str, Any]] | None = None,
    excluded_studies: list[dict[str, Any]] | None = None,
    replace_existing_studies: bool = False,
) -> str:
    """Stage 4: Configure closed taxonomy codebooks, Excel-safe cell-range dropdowns, ADO-TCM columns, and upsert core/excluded study rows."""
    return _as_json(
        coding.configure_extraction_matrix(
            project_dir=project_dir,
            clusters=clusters,
            method_codes=method_codes,
            exclusion_codes=exclusion_codes,
            studies=studies,
            excluded_studies=excluded_studies,
            replace_existing_studies=replace_existing_studies,
        )
    )


@_tool
def export_blinded_coder_workbook(
    project_dir: str,
    co_coders: list[str] | None = None,
    overlap_ratio: float = 0.2,
    output_filename: str | None = None,
) -> str:
    """Stage 5a: Export a 100%-blinded human second-coder Excel workbook (zero Coder 1 leakage) with cluster-stratified shared overlap. Never replaces an existing workbook: pass a new `output_filename` for another round."""
    return _as_json(
        reliability.export_blinded_coder_workbook(
            project_dir=project_dir,
            co_coders=co_coders,
            overlap_ratio=overlap_ratio,
            output_filename=output_filename,
        )
    )


@_tool
def compute_interrater_reliability(
    project_dir: str,
    coder2_workbook_path: str | None = None,
    columns: list[str] | None = None,
) -> str:
    """Stage 5b: Compute % Agreement, Cohen's Kappa (κ), PABAK, Landis–Koch interpretation, and itemized disagreements between Coder 1 & Coder 2. Scores the default workbook unless `coder2_workbook_path` is given."""
    return _as_json(
        reliability.compute_interrater_reliability(
            project_dir=project_dir,
            coder2_workbook_path=coder2_workbook_path,
            columns=columns,
        )
    )


@_tool
def verify_and_export_bibliography(
    project_dir: str,
    verify_online: bool = False,
    extra_references: list[dict[str, str]] | None = None,
    timeout_seconds: float = 10.0,
    mailto: str | None = None,
) -> str:
    """Stage 6: Optionally verify DOIs via Crossref/OpenAlex/Semantic Scholar and export clean Mendeley/Zotero .bib and .ris files with properly split AU lines."""
    return _as_json(
        bibliography.verify_and_export_bibliography(
            project_dir=project_dir,
            verify_online=verify_online,
            extra_references=extra_references,
            timeout_seconds=timeout_seconds,
            mailto=mailto,
        )
    )


@_tool
def generate_slr_figures(project_dir: str) -> str:
    """Stage 7a: Generate 3 publication-ready 300 DPI PNG figures directly from Search_Log.xlsx and Extraction_Matrix.xlsx."""
    return _as_json(sync_report.generate_slr_figures(project_dir=project_dir))


@_tool
def sync_manuscript_snapshot(
    project_dir: str,
    custom_abstract: str | None = None,
    regenerate_figures: bool = True,
    sync_protocol: bool = True,
) -> str:
    """Stage 7b: Build Single-Source-of-Truth synchronized DOCX & Markdown manuscript snapshot directly from Excel with embedded 300 DPI figures."""
    return _as_json(
        sync_report.sync_manuscript_snapshot(
            project_dir=project_dir,
            custom_abstract=custom_abstract,
            regenerate_figures=regenerate_figures,
            sync_protocol=sync_protocol,
        )
    )


@_tool
def run_four_way_integrity_audit(
    project_dir: str,
    save_report_json: bool = True,
) -> str:
    """Stage 8a: Run 20+ deterministic 4-way integrity checks across PDFs, Search Log, Extraction Matrix/Notes, Manuscript, Bib/RIS & Protocol."""
    return _as_json(
        audit.run_four_way_integrity_audit(
            project_dir=project_dir,
            save_report_json=save_report_json,
        )
    )


@_tool
def get_project_status(project_dir: str) -> str:
    """Stage 8b: Inspect current project completion metrics, pending queues, last audit verdict, and recommended next tool."""
    return _as_json(audit.get_project_status(project_dir=project_dir))


# =============================================================================
# 3 MCP RESOURCES
# =============================================================================


@mcp.resource("scholarflow://guide/spar4slr")
def resource_spar4slr_guide() -> str:
    """SPAR-4-SLR (Paul et al., 2021) & ADO-TCM coding framework quick reference."""
    return (
        "# SPAR-4-SLR & ADO-TCM Methodology Reference\n\n"
        "## 1. SPAR-4-SLR Three-Stage Architecture\n"
        "- **Assembling (Identification & Acquisition):** Combine 5 explicit pathways — "
        "(P1) Primary DB (e.g., Scopus), (P2) Secondary DBs (OpenAlex, Crossref, SciELO, GS/PoP), "
        "(P3) Complementary Web/Grey Literature, (P4) Initial Team Seed Corpus, and "
        "(P5) Backward & Forward Snowballing. Deduplicate deterministically.\n"
        "- **Arranging (Organization & Purification):** Screen titles/abstracts against pre-registered "
        "eligibility rules, retrieve OA PDFs legally, and log unretrieved items in a clickable manual queue.\n"
        "- **Assessing (Evaluation & Reporting):** Route verified full-text PDFs non-destructively, extract "
        "into closed-taxonomy columns + ADO-TCM, run blinded human co-coding (Cohen's Kappa & PABAK), "
        "synchronize manuscript/figures from Excel, and pass the 4-way deterministic integrity audit.\n\n"
        "## 2. ADO-TCM Synthesis Matrix\n"
        "- **ADO (What is studied):** Antecedents (A), Decisions (D), Outcomes (O).\n"
        "- **TCM (How it is studied):** Theories (T), Contexts (C), Methods (M).\n"
    )


@mcp.resource("scholarflow://guide/integrity-contract")
def resource_integrity_contract() -> str:
    """4-Way Deterministic Integrity Audit Contract."""
    return (
        "# 4-Way Deterministic Integrity Audit Contract\n\n"
        "Before submitting a systematic review or empirical manuscript, verify all 4 directions:\n"
        "1. **Physical Corpus:** Staging folder empty; 0 corrupt PDFs via PyMuPDF; 1-to-1 code ↔ filename match.\n"
        "2. **Search Log:** Exact 5-pathway Assembling, Arranging, and Assessing arithmetic; 100% clickable manual queue.\n"
        "3. **Extraction Matrix & Notes:** Unique codes; 100% closed-taxonomy completeness; Excel-safe cell-range DataValidation "
        "(0 inline >255-char formulas); 1-to-1 Markdown reading notes; exact Excluded_FullText count match.\n"
        "4. **Manuscript, Bib/RIS & Protocol:** Abstract word budget; embedded & prose-referenced 300 DPI figures; "
        "row-for-row appendix table sync; 0 forbidden legacy patterns; 100% prose citation coverage; "
        "clean .bib/.ris exports (0 '&'-joined AU lines); Protocol synchronized to locked corpus N.\n"
    )


@mcp.resource("scholarflow://templates/reading-note")
def resource_reading_note_template() -> str:
    """Standard 1-to-1 Markdown Reading Note Template."""
    return (
        "# [<Study_Code>] <Authors> (<Year>) — <Title>\n\n"
        "- **Study Code:** `<Study_Code>`\n"
        "- **DOI / Link:** <DOI>\n"
        "- **Paradigm Cluster:** <Paradigm_Cluster>\n"
        "- **Closed Method Code:** <Method_Code>\n\n"
        "## Methodology & Key Findings\n"
        "<Concise page-verified findings>\n\n"
        "## ADO–TCM Extraction\n"
        "- **Antecedents (A):** ...\n"
        "- **Decisions (D):** ...\n"
        "- **Outcomes (O):** ...\n"
        "- **Theories (T):** ...\n"
        "- **Contexts (C):** ...\n"
        "- **Methods (M):** ...\n"
    )


# =============================================================================
# 3 GUIDED MCP PROMPTS
# =============================================================================


@mcp.prompt()
def start_systematic_review(topic: str, language: str = "en", framework: str = "spar4slr") -> str:
    """Guided kickoff workflow: FINER RQ formulation, protocol confirmation, and workspace scaffolding."""
    return (
        f"You are orchestrating a reproducible systematic literature review on: '{topic}'.\n"
        f"Language preset: `{language}` | Protocol framework: `{framework}`.\n\n"
        "Follow these steps strictly:\n"
        "1. Formulate 2–3 FINER-scored research questions and propose explicit inclusion/exclusion rules "
        "(E1–E4) plus a closed coding taxonomy (Paradigm Clusters + Method Codes M1–Mn).\n"
        "2. Pause and ask the researcher to confirm the protocol before touching any records.\n"
        "3. Once confirmed, call `init_research_project` to scaffold the reproducible workspace.\n"
    )


@mcp.prompt()
def run_screening_and_extraction_cycle(project_dir: str) -> str:
    """Guided prompt for multi-DB ingestion, hybrid OA/manual PDF retrieval, routing, and blinded reliability check."""
    return (
        f"Continue the reproducible SLR cycle for project: `{project_dir}`.\n\n"
        "1. Call `get_project_status` first to inspect current stage counts.\n"
        "2. Ingest database exports with `ingest_and_deduplicate_exports`. If the researcher explicitly approves external LLM triage (`allow_external_api=True`), optionally run Stage 1c `run_multi_agent_blinded_screening`, present `human_review_queue` for human sign-off on all provisional exclusions, and then update `reconcile_flow_counts`.\n"
        "3. Retrieve legal OA PDFs via `fetch_open_access_pdfs` (never bypass CAPTCHAs) and log remaining items via `build_manual_download_queue`.\n"
        "4. Route reviewed full texts with `route_corpus_files` and lock closed codes via `configure_extraction_matrix`.\n"
        "5. Export a zero-leakage blinded workbook via `export_blinded_coder_workbook`, then compute κ & PABAK via `compute_interrater_reliability`.\n"
    )


@mcp.prompt()
def pre_submission_integrity_gate(project_dir: str) -> str:
    """Pre-submission gate: verify BibTeX/RIS, sync data-driven manuscript/figures, and run 4-way integrity audit."""
    return (
        f"Execute the mandatory pre-submission integrity gate for `{project_dir}`:\n\n"
        "1. Export and verify bibliography via `verify_and_export_bibliography`.\n"
        "2. Regenerate 300 DPI figures and sync the Single-Source-of-Truth manuscript via `sync_manuscript_snapshot`.\n"
        "3. Run `run_four_way_integrity_audit`.\n"
        "4. If ANY check fails, report exact failing IDs and remediate before proceeding to simulated 5-reviewer peer review.\n"
    )


def main() -> None:
    """CLI entrypoint for `scholarflow-mcp` (stdio transport)."""
    mcp.run()


if __name__ == "__main__":
    main()
