# ScholarFlow MCP Architecture

## Design Philosophy: Separation of Reasoning and Determinism

Large Language Models excel at research scoping, conceptual synthesis, qualitative appraisal, and academic prose—but they are **unreliable at exact counting, file-system consistency, binary Excel XML rules, and cross-artifact synchronization**.

ScholarFlow splits responsibilities cleanly across three explicit boundaries (16 MCP tools total):

1. **Agent Skill Layer (`skills/scholarflow/SKILL.md`):** Guides methodological choices, human confirmation checkpoints, FINER RQ formulation, and untrusted third-party data boundaries.
2. **Deterministic MCP Core (15 Tools in `src/scholarflow_mcp/`):** Executes every state-mutating, arithmetic, binary-file, Excel DataValidation, human reliability (`Stage 5a/5b`), and 4-way verification operation in pure, deterministic Python.
3. **Opt-In Stochastic Multi-Agent Triage (`Stage 1c`, Tool `run_multi_agent_blinded_screening`):** An explicitly isolated, non-deterministic pre-screening helper over OpenAI-compatible HTTPS endpoints (`ADAPTION_BASE_URL`, defaulting to Adaption hosted models). Requires `allow_external_api=True` before any study text leaves the machine, never silently falls back to heuristics, marks AI agreement (`ai_inter_model_agreement`) as non-human (`is_human_interrater_reliability: False`), and places all provisional exclusions/disagreements into `human_review_queue` before `Stage 1b` (`reconcile_flow_counts`).

## Single Source of Truth & 4-Way Audit Graph

```mermaid
graph TD
    PDF["Direction 1: Physical Corpus\n(1_Core, 3_Excluded, PyMuPDF)"]
    LOG["Direction 2: Search Log\n(5-Pathway Flow + Clickable Queue)"]
    MAT["Direction 3: Extraction Matrix & Notes\n(Closed Codes, Safe Dropdowns, 1-to-1 MD)"]
    DOC["Direction 4: Manuscript, Bib/RIS & Protocol\n(DOCX, 300 DPI Figs, Citations, Protocol N)"]

    PDF <--> MAT
    LOG <--> MAT
    MAT <--> DOC
    LOG <--> DOC
    PDF <--> DOC
```

## Key Engineering Safeguards

- **Excel 255-Character DataValidation Guard:** Inline list dropdowns in OOXML (`formula1='"a,b,c"'`) silently corrupt Excel workbooks once the joined string exceeds 255 characters. ScholarFlow exclusively writes cell-range formulas (`=Codebook!$A$2:$A$N`) and audits every workbook to detect any accidental inline overflow.
- **Zero-Leakage Blinded Co-Coding:** `export_blinded_coder_workbook` reads Coder 1's `Paradigm_Cluster` purely in memory to stratify the shared overlap sample across clusters, then emits a clean standalone Excel workbook containing **zero Coder 1 classification columns**.
- **Clean RIS Author Splitting:** Many reference managers choke when multi-author strings containing `&` are dumped into a single `AU  -` line. `bibliography.py` normalizes `;`, `and`, and `&` separators into individual `AU  -` tags, and `audit.py` explicitly fails if any `&` appears in an `AU  -` line.
- **Ethical OA Retrieval Boundary:** `acquisition.py` strictly inspects HTTP responses for CAPTCHA and anti-bot challenge signatures and immediately aborts without attempting circumvention, routing restricted papers to the clickable manual download queue.
