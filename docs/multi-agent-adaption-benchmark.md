# Stage 1c Multi-Agent Blinded Triage E2E Smoke Test & Methodological Safeguards (`v0.2.1`)

> **Stage 1c (`run_multi_agent_blinded_screening`) — Opt-In Heterogeneous 3-Model Title/Abstract Triage with Researcher Exclusion Review Queue**

## 1. Architectural & Methodological Safeguards

Unlike ScholarFlow's **15 deterministic reproducibility tools**, Stage 1c (`run_multi_agent_blinded_screening`) invokes external hosted language models and is therefore **explicitly marked non-deterministic (`deterministic: False`) and opt-in (`allow_external_api=True` required)**:

1. **Explicit Data-Egress Consent (`allow_external_api=True`):**
   - Prevents accidental transmission of unpublished or confidential study corpora to external endpoints.
   - Supports any OpenAI-compatible HTTPS `/chat/completions` provider via `ADAPTION_BASE_URL` and `ADAPTION_API_KEY` (defaulting to Adaption hosted inference `https://api.prod.adaptionlabs.ai/api/v1`), while refusing non-HTTPS remote URLs.
2. **Heterogeneous Multi-Model Blindness (`Coder_A` ⊥ `Coder_B` + `Adjudicator`):**
   - **`Coder_A` (`qwen-SEA-LION-v5-397b-a17b-plus` default):** Bilingual English + ASEAN/Indonesian research-question & methodological scope screener.
   - **`Coder_B` (`deepseek-v4.1-flash-1017` default):** Independent model family evaluating closed-taxonomy eligibility (`E1..En`), **100%-blinded** to `Coder_A`'s prompt, reasoning, and decision.
   - **`Adjudicator` (`glm-5.3-flash` default):** Invoked **strictly on `Coder_A != Coder_B` disagreements**.
3. **Strict Separation of AI Inter-Model Agreement vs. Human IRR:**
   - Reports `ai_inter_model_agreement` (`is_human_interrater_reliability: False`) with an explicit reporting warning so researchers never conflate Stage 1c AI triage agreement with Stage 5a/5b blinded **human** co-coder reliability (`export_blinded_coder_workbook` + `compute_interrater_reliability`).
4. **No Silent Heuristic Fallback & Mandatory Human Exclusion Queue:**
   - Missing `ADAPTION_API_KEY` under `mode="adaption"` fails closed (`ValueError`), and upstream HTTP/schema failures route records directly to `NEEDS_HUMAN_REVIEW` (never substituting silent keyword rules).
   - Every provisional `EXCLUDE`, model disagreement, and low-confidence record is placed in `human_review_queue` for researcher confirmation before updating Stage 1b `reconcile_flow_counts`.
   - Domain-agnostic offline preview is available only when explicitly requested via `mode="lexical_preview"` (`ai_inter_model_agreement: None`, `blinded_isolation_verified: False`).

---

## 2. Live 4-Record E2E Connectivity & Schema Smoke Test (`api.prod.adaptionlabs.ai`, 2026-12-22)

Evaluated live against `https://api.prod.adaptionlabs.ai/api/v1/chat/completions` on a 4-record bilingual (English + Bahasa Indonesia) connectivity and schema-validation smoke test (`SLR-01..SLR-04`; validates live API transport, JSON parsing, and bilingual taxonomy routing rather than large-corpus sensitivity/specificity):

| Record ID | Language & Study Type | `Coder_A` (`qwen-SEA-LION-v5-397b-a17b-plus`) | `Coder_B` (`deepseek-v4.1-flash-1017`) | Blinded Agreement | Provisional Triage & Human Queue |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `SLR-01` | EN — Empirical GeoAI XGBoost mass appraisal ($N = 4,820$) | `INCLUDE` | `INCLUDE` | Yes | `INCLUDE` |
| `SLR-02` | ID — Empirical spatial hedonic ZNT valuation in Surabaya ($N = 1,350$) | `INCLUDE` | `INCLUDE` | Yes | `INCLUDE` |
| `SLR-03` | EN — Editorial on interior lighting aesthetics | `EXCLUDE` (`E3`) | `EXCLUDE` (`E3`) | Yes | `EXCLUDE` (`E3`, queued in `human_review_queue`) |
| `SLR-04` | EN — Qualitative legal history without valuation sample/model | `EXCLUDE` (`E2`) | `EXCLUDE` (`E2`) | Yes | `EXCLUDE` (`E2`, queued in `human_review_queue`) |

- **Latency:** `13.08 s` across `8` live hosted reasoning completions (`~1.64 s` / call at `max_tokens = 1600`).
- **Token limit since 2026-12-28:** harder records need more reasoning than this smoke test. In a live screening run, `Coder_A` used a median of about `800` and up to `4,200` completion tokens (13% of replies above `1,600`), and the Adjudicator `1,500` to `7,000` at about `90` tokens per second. The defaults are therefore `max_tokens = 12000` and `timeout_seconds = 180`; replies that are still cut off appear in `upstream_errors` as `truncated_at_max_tokens`.
- **AI Inter-Model Agreement (`is_human_interrater_reliability: False`):** `100.0%` (`Kappa = 1.0000`, `PABAK = 1.0000`).
- **Automated Test Suite:** `30/30` `pytest` suites passing (`0` ruff warnings, `0` secret leaks).
