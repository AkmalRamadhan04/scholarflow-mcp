"""Regression tests: review counts, audit verdicts, and human-review routing must be correct."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from docx import Document

from scholarflow_mcp.config import ProjectConfig
from scholarflow_mcp.core import audit, coding, discovery, records, reliability, scaffold, screening
from tests.conftest import install_mock_httpx


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    root = tmp_path / "slr"
    scaffold.init_research_project(str(root), "Review Count SLR")
    return root


def _csv(path: Path, *rows: str) -> str:
    path.write_text("Title,Authors,Year,DOI\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return str(path)


def _rows(proj: Path, file_key: str, sheet_attr: str) -> list[dict[str, Any]]:
    cfg = ProjectConfig.load(proj)
    ws = openpyxl.load_workbook(cfg.resolve_path(proj, file_key))[getattr(cfg.preset(), sheet_attr)]
    headers = [c.value for c in ws[1]]
    return [dict(zip(headers, row, strict=True)) for row in ws.iter_rows(min_row=2, values_only=True) if any(row)]


def _candidates(proj: Path) -> list[dict[str, Any]]:
    return _rows(proj, "search_log_file", "sheet_candidates")


def _flow(proj: Path) -> dict[str, int]:
    return {r["Key"]: r["Count"] for r in _rows(proj, "search_log_file", "sheet_flow")}


# =============================================================================
# Stage 1a: deduplication
# =============================================================================


def test_same_title_and_year_with_different_dois_are_two_records(proj: Path, tmp_path: Path) -> None:
    export = _csv(tmp_path / "a.csv", "Editorial,Smith,2024,10.1/a", "Editorial,Jones,2024,10.1/b")

    res = records.ingest_and_deduplicate_exports(str(proj), [{"path": export}])

    assert (res["unique_records_total"], res["duplicates_removed"]) == (2, 0)
    assert [r["DOI"] for r in _candidates(proj)] == ["10.1/a", "10.1/b"]


@pytest.mark.parametrize(
    ("rows", "expected_unique"),
    [
        (("Editorial,A,2024,10.1/a", "Editorial,A,2024,"), 1),
        (("Editorial,A,2024,", "Editorial,A,2024,10.1/a"), 1),
        (("Editorial,A,2024,", "Editorial,A,2024,"), 1),
        # The record without DOI is one of the two; the order of the rows must not change the total
        (("Editorial,A,2024,", "Editorial,A,2024,10.1/a", "Editorial,B,2024,10.1/b"), 2),
        (("Editorial,A,2024,10.1/a", "Editorial,A,2024,", "Editorial,B,2024,10.1/b"), 2),
    ],
)
def test_title_match_still_deduplicates_when_a_doi_is_missing(
    proj: Path, tmp_path: Path, rows: tuple[str, ...], expected_unique: int
) -> None:
    res = records.ingest_and_deduplicate_exports(str(proj), [{"path": _csv(tmp_path / "a.csv", *rows)}])
    assert res["unique_records_total"] == expected_unique


def test_same_title_with_different_dois_is_flagged_as_near_duplicate(proj: Path, tmp_path: Path) -> None:
    """Kept as two records, but surfaced for a human check (e.g., preprint vs. journal version)."""
    export = _csv(tmp_path / "a.csv", "Urban Parks,Smith,2024,10.1/a", "Urban Parks,Smith,2024,10.1/b")

    res = records.ingest_and_deduplicate_exports(str(proj), [{"path": export}], detect_near_duplicates=True)

    assert [(p["doi_a"], p["doi_b"]) for p in res["near_duplicate_candidates"]] == [("10.1/a", "10.1/b")]


def test_incremental_import_adds_to_flow_counts_and_skips_old_duplicates(proj: Path, tmp_path: Path) -> None:
    first = _csv(tmp_path / "a.csv", *(f"Study number {i},A,2024,10.1/{i}" for i in range(10)))
    second = _csv(
        tmp_path / "b.csv",
        "Study number 3,A,2024,10.1/3",  # already imported (DOI)
        "Study number 4,A,2024,",  # already imported (title + year)
        "Something else entirely,B,2023,10.1/new",
    )
    records.ingest_and_deduplicate_exports(str(proj), [{"path": first, "pathway": "pathway_1_primary_db"}])

    res = records.ingest_and_deduplicate_exports(
        str(proj), [{"path": second, "pathway": "pathway_5_snowballing"}], reset_existing=False
    )

    cands = _candidates(proj)
    assert len(cands) == 11
    assert len({r["Record_ID"] for r in cands}) == 11
    flow = _flow(proj)
    assert flow["pathway_1_primary_db"] == 10
    assert flow["pathway_5_snowballing"] == 1
    assert flow["total_unique_screened"] == 11
    assert res["duplicates_removed"] == 2
    assert res["unique_records_total"] == 1
    assert res["flow_total_unique_screened"] == 11


def test_incremental_import_keeps_manual_counts_of_pathways_without_rows(proj: Path, tmp_path: Path) -> None:
    records.ingest_and_deduplicate_exports(str(proj), [{"path": _csv(tmp_path / "a.csv", "One,A,2024,10.1/1")}])
    records.reconcile_flow_counts(str(proj), {"pathway_4_team_seed": 5, "total_unique_screened": 6})

    records.ingest_and_deduplicate_exports(
        str(proj),
        [{"path": _csv(tmp_path / "b.csv", "Two,B,2024,10.1/2"), "pathway": "pathway_5_snowballing"}],
        reset_existing=False,
    )

    flow = _flow(proj)
    assert flow["pathway_4_team_seed"] == 5
    assert flow["total_unique_screened"] == 7


@pytest.mark.parametrize(
    ("deleted_row", "expected_ids"),
    [
        (3, ["R0001", "R0003", "R0004", "R0005", "R0006"]),
        (None, ["R0001", "R0002", "R0003", "R0004", "R0005", "R0006"]),
    ],
)
def test_incremental_import_never_reuses_a_record_id_in_the_log(
    proj: Path, tmp_path: Path, deleted_row: int | None, expected_ids: list[str]
) -> None:
    export = _csv(tmp_path / "a.csv", *(f"Study number {i},A,2024,10.1/{i}" for i in range(4)))
    records.ingest_and_deduplicate_exports(str(proj), [{"path": export}])
    if deleted_row:
        log = proj / "03_Extraction_Coding" / "Search_Log.xlsx"
        wb = openpyxl.load_workbook(log)
        wb["Candidates"].delete_rows(deleted_row)
        wb.save(log)

    export = _csv(tmp_path / "b.csv", "Newest paper,B,2024,10.1/y", "Other topic,B,2024,10.1/z")
    records.ingest_and_deduplicate_exports(str(proj), [{"path": export}], reset_existing=False)

    assert [r["Record_ID"] for r in _candidates(proj)] == expected_ids


def test_incremental_import_numbers_after_custom_record_ids(proj: Path, tmp_path: Path) -> None:
    export = _csv(tmp_path / "a.csv", "One,A,2024,10.1/1", "Two,A,2024,10.1/2")
    records.ingest_and_deduplicate_exports(str(proj), [{"path": export}])
    log = proj / "03_Extraction_Coding" / "Search_Log.xlsx"
    wb = openpyxl.load_workbook(log)
    wb["Candidates"]["A2"], wb["Candidates"]["A3"] = "SCOPUS-9000", 7
    wb.save(log)

    export = _csv(tmp_path / "b.csv", "Three,B,2024,10.1/3")
    records.ingest_and_deduplicate_exports(str(proj), [{"path": export}], reset_existing=False)

    assert _candidates(proj)[-1]["Record_ID"] == "R0003"


def test_reset_import_still_replaces_everything(proj: Path, tmp_path: Path) -> None:
    records.ingest_and_deduplicate_exports(
        str(proj), [{"path": _csv(tmp_path / "a.csv", "One,A,2024,10.1/1", "Two,A,2024,10.1/2")}]
    )

    records.ingest_and_deduplicate_exports(
        str(proj), [{"path": _csv(tmp_path / "b.csv", "One,A,2024,10.1/1"), "pathway": "pathway_2_secondary_db"}]
    )

    assert [r["Title"] for r in _candidates(proj)] == ["One"]
    flow = _flow(proj)
    assert (flow["pathway_1_primary_db"], flow["pathway_2_secondary_db"]) == (0, 1)
    assert flow["total_unique_screened"] == 1


# =============================================================================
# Stage 0b: federated search
# =============================================================================


def _mock_search(monkeypatch: pytest.MonkeyPatch, *works: tuple[str, str]) -> dict[str, Any]:
    for var in ("SCISPACE_API_KEY", "SEMANTIC_SCHOLAR_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "api.openalex.org"
        return httpx.Response(
            200, json={"results": [{"title": t, "publication_year": 2024, "doi": d} for t, d in works]}
        )

    install_mock_httpx(monkeypatch, handler)
    return discovery.search_scholarly_literature("editorial", use_crossref=False)


def test_search_keeps_similar_titles_with_different_dois(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _mock_search(monkeypatch, ("Editorial", "10.1/a"), ("Editorial", "10.1/b"))
    assert [r["doi"] for r in res["results"]] == ["10.1/a", "10.1/b"]
    assert res["duplicates_removed"] == 0


def test_search_still_merges_similar_titles_when_a_doi_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _mock_search(monkeypatch, ("Urban Parks", ""), ("Urban Parks", "10.1/a"), ("Urban Parks", "10.1/b"))
    assert [r["doi"] for r in res["results"]] == ["10.1/a", "10.1/b"]
    assert res["duplicates_removed"] == 1


# =============================================================================
# Stage 4: excluded full-text list
# =============================================================================

EXCLUDED = {
    "record_id": "EX01",
    "authors": "Ericson, H.",
    "year": "2020",
    "title": "Editorial Note",
    "exclusion_code": "E3",
    "reason_detail": "Editorial",
}


def _excluded(proj: Path) -> list[dict[str, Any]]:
    return _rows(proj, "extraction_matrix_file", "sheet_excluded_ft")


def test_resending_excluded_studies_does_not_duplicate_them(proj: Path) -> None:
    no_id = {**EXCLUDED, "record_id": "", "title": "Without ID"}
    coding.configure_extraction_matrix(str(proj), excluded_studies=[EXCLUDED, no_id])

    res = coding.configure_extraction_matrix(str(proj), excluded_studies=[EXCLUDED, no_id])

    assert res["total_excluded_fulltext"] == 2
    assert [r["Title"] for r in _excluded(proj)] == ["Editorial Note", "Without ID"]


def test_excluded_study_can_be_updated_and_extended(proj: Path) -> None:
    coding.configure_extraction_matrix(str(proj), excluded_studies=[EXCLUDED])

    res = coding.configure_extraction_matrix(
        str(proj),
        excluded_studies=[
            {"record_id": "EX01", "exclusion_code": "E1"},
            {**EXCLUDED, "record_id": "EX02", "title": "Another"},
        ],
    )

    assert res["total_excluded_fulltext"] == 2
    first, second = _excluded(proj)
    assert (first["Exclusion_Code"], first["Title"], first["Category"]) == ("E1", "Editorial Note", "Excluded")
    assert (second["Record_ID"], second["Title"]) == ("EX02", "Another")


def test_excluded_studies_sharing_a_placeholder_id_are_not_merged(proj: Path) -> None:
    coding.configure_extraction_matrix(
        str(proj),
        excluded_studies=[{**EXCLUDED, "record_id": "-", "title": "A"}, {**EXCLUDED, "record_id": "-", "title": "B"}],
    )
    assert [r["Title"] for r in _excluded(proj)] == ["A", "B"]


# =============================================================================
# Stage 8: integrity audit
# =============================================================================


def _audit_check(proj: Path, check_id: str) -> dict[str, Any]:
    report = audit.run_four_way_integrity_audit(str(proj), save_report_json=False)
    return next(c for c in report["checks"] if c["id"] == check_id)


@pytest.mark.parametrize(
    ("protocol_n", "expected"),
    [
        ("N = 5 studies", True),
        ("N = 5.", True),
        ("N = 5, locked", True),
        ("N = 52 studies", False),
        ("N = 5.000 studies", False),
        ("N = 5,000 studies", False),
        ("N = 15 studies", False),
    ],
)
def test_audit_compares_the_whole_protocol_corpus_number(
    proj: Path, synthetic_studies: list[dict[str, str]], protocol_n: str, expected: bool
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:5])
    path = proj / "00_Admin" / "Review_Protocol.docx"
    doc = Document(path)
    for p in doc.paragraphs:
        if "Locked Core Corpus:" in p.text:
            p.text = f"Locked Core Corpus: {protocol_n}"
    doc.save(path)

    assert _audit_check(proj, "D4_09_protocol_synced_with_corpus")["passed"] is expected


def _write_manuscript(proj: Path, prose: str, *references: str) -> None:
    doc = Document()
    doc.add_paragraph(prose)
    doc.add_paragraph("REFERENCES")
    for ref in references:
        doc.add_paragraph(ref)
    doc.save(proj / "01_Manuscript" / "Manuscript_Sync.docx")


@pytest.mark.parametrize(
    ("reference", "uncited"),
    [
        ("World Bank. (2020). Green growth report.", "bank (2020)"),
        ("World Bank (2020). Green growth report.", "bank (2020)"),
        ("UNESCO. (2019). Heritage (1972-2018).", "unesco (2019)"),
        ("World Bank (WB). (2020). Green growth report.", "bank (2020)"),
        ("Alvarez, M., & Chen, L. (2021). Pocket parks.", "alvarez (2021)"),
        ("Alvarez, M. (Ed.). (2021). Pocket parks.", "alvarez (2021)"),
    ],
)
def test_audit_checks_that_every_reference_is_cited(
    proj: Path, synthetic_studies: list[dict[str, str]], reference: str, uncited: str
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:1])
    check_id = "D4_07_references_100pct_cited_in_prose"

    _write_manuscript(proj, "This prose cites nobody.", reference)
    check = _audit_check(proj, check_id)
    assert (check["passed"], check["detail"]) == (False, [uncited])

    surname, year = uncited.split(" ", 1)
    _write_manuscript(proj, f"As shown by {surname.title()} {year}.", reference)
    assert _audit_check(proj, check_id)["passed"] is True


def test_audit_survives_a_reference_without_an_author_name(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:1])
    _write_manuscript(proj, "Prose.", ". (2020). Untitled.")
    assert _audit_check(proj, "D4_07_references_100pct_cited_in_prose")["passed"] is True


# =============================================================================
# Stage 1c: model confidence
# =============================================================================


@pytest.mark.parametrize(
    "confidence_field",
    [
        '"confidence": NaN,',
        '"confidence": Infinity,',
        '"confidence": -Infinity,',
        '"confidence": "nan",',
        '"confidence": 1e999,',
        '"confidence": "high",',
        '"confidence": "",',
        '"confidence": null,',
        '"confidence": 55,',  # a percentage must not count as certainty
        '"confidence": 1.7,',
        '"confidence": -2,',
        "",
    ],
)
def test_unusable_model_confidence_goes_to_human_review(
    monkeypatch: pytest.MonkeyPatch, confidence_field: str
) -> None:
    monkeypatch.setenv("ADAPTION_API_KEY", "sk-test-adaption")
    monkeypatch.delenv("ADAPTION_BASE_URL", raising=False)
    reply = f'{{"decision": "INCLUDE", {confidence_field} "rationale": "ok"}}'
    install_mock_httpx(
        monkeypatch, lambda _r: httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
    )

    res = screening.run_multi_agent_blinded_screening(
        candidates=[{"record_id": "R0001", "title": "Urban Parks"}], allow_external_api=True
    )

    assert res["results"][0]["requires_human_confirmation"] is True
    assert [q["record_id"] for q in res["human_review_queue"]] == ["R0001"]
    json.dumps(res, allow_nan=False)


def test_usable_model_confidence_is_unchanged() -> None:
    def conf(value: Any) -> float:
        payload = {"decision": "INCLUDE", "confidence": value, "rationale": "ok"}
        return screening._normalize_decision_payload(payload, {"E1": "E1: x"})["confidence"]

    assert [conf(v) for v in (0.93, 1, 0, "0.5")] == [0.93, 1.0, 0.0, 0.5]


# =============================================================================
# Stage 5a: blinded coder workbook
# =============================================================================


@pytest.mark.parametrize("co_coders", [["  "], ["", " "]])
def test_blank_coder_names_fall_back_to_the_default_coder(
    proj: Path, synthetic_studies: list[dict[str, str]], co_coders: list[str]
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)

    res = reliability.export_blinded_coder_workbook(str(proj), co_coders=co_coders)

    assert res["workload_summary"] == {"Coder 2": 6}
    assert Path(res["blinded_workbook_path"]).exists()
