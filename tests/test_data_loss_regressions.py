"""Regression tests: tools must never erase, overwrite, or misplace existing research data."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import pytest
from docx import Document

from scholarflow_mcp.config import ProjectConfig
from scholarflow_mcp.core import acquisition, coding, corpus, records, reliability, scaffold
from tests.conftest import create_valid_pdf, create_valid_pdf_bytes


def _init(proj: Path, **kwargs: Any) -> dict[str, Any]:
    return scaffold.init_research_project(str(proj), "Data Safety SLR", **kwargs)


def _rows(proj: Path, file_key: str, sheet_attr: str) -> list[dict[str, Any]]:
    cfg = ProjectConfig.load(proj)
    ws = openpyxl.load_workbook(cfg.resolve_path(proj, file_key))[getattr(cfg.preset(), sheet_attr)]
    headers = [c.value for c in ws[1]]
    return [dict(zip(headers, row, strict=True)) for row in ws.iter_rows(min_row=2, values_only=True) if any(row)]


def _files(folder: Path) -> set[str]:
    return {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}


# =============================================================================
# Stage 0: re-running init on an existing project
# =============================================================================


def test_reinit_keeps_search_log_matrix_and_protocol(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    first = _init(proj)

    export = tmp_path / "scopus.csv"
    export.write_text("Title,Authors,Year,DOI\nUrban Parks,Smith,2021,10.1/a\n", encoding="utf-8")
    records.ingest_and_deduplicate_exports(str(proj), [{"path": str(export)}])
    coding.configure_extraction_matrix(
        str(proj), studies=[{"study_code": "S01", "title": "Urban Parks", "key_findings": "6.4% premium"}]
    )
    protocol = proj / "00_Admin" / "Review_Protocol.docx"
    doc = Document(protocol)
    doc.add_paragraph("Hand-written eligibility rationale")
    doc.save(protocol)

    second = _init(proj)

    assert [r["Title"] for r in _rows(proj, "search_log_file", "sheet_candidates")] == ["Urban Parks"]
    flow = {r["Key"]: r["Count"] for r in _rows(proj, "search_log_file", "sheet_flow")}
    assert flow["total_unique_screened"] == 1
    assert [r["Key_Findings"] for r in _rows(proj, "extraction_matrix_file", "sheet_matrix")] == ["6.4% premium"]
    assert "Hand-written eligibility rationale" in [p.text for p in Document(protocol).paragraphs]
    assert second["status"] == "ok"
    assert second["created_files"] == []
    assert first["preserved_files"] == []
    assert sorted(second["preserved_files"]) == sorted(first["created_files"])


def test_reinit_keeps_customized_config_and_language(tmp_path: Path) -> None:
    """Defaults must not replace a customized taxonomy or switch the project to another language preset."""
    proj = tmp_path / "slr_id"
    _init(proj, language="id", framework="prisma2020", research_questions=["RQ1: asli"])
    coding.configure_extraction_matrix(str(proj), clusters=["Klaster X"], method_codes=["K1: Survei"])
    before = (proj / "scholarflow.yaml").read_text(encoding="utf-8")
    files_before = _files(proj)

    res = _init(proj)

    assert (proj / "scholarflow.yaml").read_text(encoding="utf-8") == before
    assert _files(proj) == files_before
    assert (res["language"], res["framework"]) == ("id", "prisma2020")


def test_reinit_recreates_only_missing_files(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "title": "Kept"}])
    (proj / "03_Extraction_Coding" / "Search_Log.xlsx").unlink()

    res = _init(proj)

    assert [Path(f).name for f in res["created_files"]] == ["Search_Log.xlsx"]
    assert (proj / "03_Extraction_Coding" / "Search_Log.xlsx").exists()
    assert [r["Title"] for r in _rows(proj, "extraction_matrix_file", "sheet_matrix")] == ["Kept"]


# =============================================================================
# Stage 3: reading notes, file-name collisions & path containment
# =============================================================================

CORE_DECISION = {
    "source_filename": "x.pdf",
    "destination": "core",
    "study_code": "S01",
    "authors": "Smith, J.",
    "year": "2020",
}


def test_resending_a_routing_decision_keeps_edited_reading_note(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    create_valid_pdf(proj / "02_Literature" / "2_Unclassified" / "x.pdf")
    first = corpus.route_corpus_files(str(proj), [CORE_DECISION])
    note = proj / "03_Extraction_Coding" / "Reading_Notes" / "S01_Smith_2020.md"
    note.write_text("MY OWN READING NOTES", encoding="utf-8")

    second = corpus.route_corpus_files(str(proj), [CORE_DECISION])

    assert note.read_text(encoding="utf-8") == "MY OWN READING NOTES"
    assert second["routed"][0]["status"] == "already_moved"
    assert second["routed"][0]["reading_note_rel"] == "Reading_Notes/S01_Smith_2020.md"
    assert (first["notes_created_count"], first["notes_preserved_count"]) == (1, 0)
    assert (second["notes_created_count"], second["notes_preserved_count"]) == (0, 1)


def test_safe_move_refuses_to_replace_a_different_file(tmp_path: Path) -> None:
    src = create_valid_pdf(tmp_path / "in" / "new.pdf", "New paper")
    dst = create_valid_pdf(tmp_path / "out" / "paper.pdf", "Old paper")
    old_bytes = dst.read_bytes()

    with pytest.raises(FileExistsError):
        corpus._safe_move(src, dst)

    assert dst.read_bytes() == old_bytes
    assert src.exists()


def test_safe_move_still_accepts_an_identical_copy(tmp_path: Path) -> None:
    data = create_valid_pdf_bytes("Same paper")
    src, dst = tmp_path / "again.pdf", tmp_path / "paper.pdf"
    src.write_bytes(data)
    dst.write_bytes(data)

    assert corpus._safe_move(src, dst) == "moved"
    assert dst.read_bytes() == data
    assert not src.exists()


def test_routing_reports_name_conflicts_and_continues(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    unclass = proj / "02_Literature" / "2_Unclassified"
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        create_valid_pdf(unclass / name, f"Paper {name}")
    a_bytes = (unclass / "a.pdf").read_bytes()

    res = corpus.route_corpus_files(
        str(proj),
        [
            {**CORE_DECISION, "source_filename": "a.pdf"},
            {**CORE_DECISION, "source_filename": "b.pdf"},  # same code, author & year -> same target name
            {"source_filename": "c.pdf", "destination": "background"},
        ],
    )

    assert (proj / "02_Literature" / "1_Core" / "S01_Smith_2020.pdf").read_bytes() == a_bytes
    assert (unclass / "b.pdf").exists()
    assert (proj / "02_Literature" / "6_Background" / "c.pdf").exists()
    assert res["status"] == "partial_with_name_conflicts"
    assert res["routed_count"] == 2
    assert res["name_conflicts_count"] == 1
    assert Path(res["name_conflicts"][0]["file"]).name == "b.pdf"
    assert Path(res["name_conflicts"][0]["existing_target"]).name == "S01_Smith_2020.pdf"


@pytest.mark.parametrize(
    "overrides",
    [
        {"target_filename": "../../../OUTSIDE.pdf"},
        {"target_filename": "../3_Excluded/wrong_folder.pdf"},
        {"target_filename": "{abs}/OUTSIDE.pdf"},
        {"study_code": "../../../OUTSIDE"},
        {"study_code": "../../../OUTSIDE", "target_filename": "fine.pdf"},  # the reading note would escape
    ],
)
def test_routing_refuses_targets_outside_the_destination_folder(
    tmp_path: Path, overrides: dict[str, str]
) -> None:
    proj = tmp_path / "deep" / "slr"
    _init(proj)
    create_valid_pdf(proj / "02_Literature" / "2_Unclassified" / "x.pdf")
    before = _files(tmp_path)
    decision = {**CORE_DECISION, **{k: v.format(abs=tmp_path.as_posix()) for k, v in overrides.items()}}

    with pytest.raises(ValueError, match="outside"):
        corpus.route_corpus_files(str(proj), [decision])

    assert _files(tmp_path) == before


def test_routing_still_accepts_plain_and_nested_target_names(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    unclass = proj / "02_Literature" / "2_Unclassified"
    create_valid_pdf(unclass / "x.pdf", "One")
    create_valid_pdf(unclass / "y.pdf", "Two")

    corpus.route_corpus_files(
        str(proj),
        [
            {"source_filename": "x.pdf", "destination": "background", "target_filename": "Plain name.pdf"},
            {"source_filename": "y.pdf", "destination": "background", "target_filename": "theme/nested.pdf"},
        ],
    )

    assert _files(proj / "02_Literature" / "6_Background") == {"Plain name.pdf", "theme/nested.pdf"}


def test_resending_routing_decisions_logs_each_file_once(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    for name in ("e.pdf", "m.pdf"):
        create_valid_pdf(proj / "02_Literature" / "2_Unclassified" / name, name)
    excluded = {"source_filename": "e.pdf", "destination": "excluded", "study_code": "EX1", "reason": "Editorial"}
    misfiltered = {"source_filename": "m.pdf", "destination": "misfiltered", "reason": "Botany"}
    log = proj / "03_Extraction_Coding" / "Reading_Notes" / "_Excluded_FullText.md"
    manifest = proj / "02_Literature" / "archive_misfiltered" / "_Manifest_Misfiltered.csv"

    corpus.route_corpus_files(str(proj), [excluded, misfiltered])
    log_before, manifest_before = log.read_text(encoding="utf-8"), manifest.read_text(encoding="utf-8")
    assert (log_before.count("**EX1**"), manifest_before.count("m.pdf")) == (1, 1)

    corpus.route_corpus_files(str(proj), [excluded, misfiltered])
    assert log.read_text(encoding="utf-8") == log_before
    assert manifest.read_text(encoding="utf-8") == manifest_before

    # A changed reason is new information (also when it only shortens the logged text), so it is logged
    corpus.route_corpus_files(str(proj), [{**excluded, "reason": "Edit"}, {**misfiltered, "reason": "Bot"}])
    assert log.read_text(encoding="utf-8").count("**EX1**") == 2
    assert manifest.read_text(encoding="utf-8").count("m.pdf") == 2


# =============================================================================
# Stage 5a: blinded workbook location
# =============================================================================


@pytest.mark.parametrize("output_filename", ["../../OUTSIDE.xlsx", "{abs}/OUTSIDE.xlsx"])
def test_blinded_export_refuses_to_write_outside_the_extraction_folder(
    tmp_path: Path, output_filename: str
) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "title": "T"}])
    before = _files(tmp_path)

    with pytest.raises(ValueError, match="outside"):
        reliability.export_blinded_coder_workbook(
            str(proj), output_filename=output_filename.format(abs=tmp_path.as_posix())
        )

    assert _files(tmp_path) == before


@pytest.mark.parametrize("output_filename", ["Coder_B.xlsx", "round2/Coder_B.xlsx"])
def test_blinded_export_still_accepts_custom_names(tmp_path: Path, output_filename: str) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "title": "T"}])

    res = reliability.export_blinded_coder_workbook(str(proj), output_filename=output_filename)

    assert Path(res["blinded_workbook_path"]) == proj / "03_Extraction_Coding" / output_filename
    assert Path(res["blinded_workbook_path"]).exists()


def test_blinded_export_keeps_ratings_already_entered_by_the_second_coder(
    tmp_path: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)
    sheet = Path(reliability.export_blinded_coder_workbook(str(proj))["blinded_workbook_path"])
    wb = openpyxl.load_workbook(sheet)
    for row, study in enumerate(synthetic_studies, start=2):
        wb["Blinded_Coding_Sheet"].cell(row, 8).value = study["paradigm_cluster"]
    wb.save(sheet)
    filled = sheet.read_bytes()

    with pytest.raises(FileExistsError, match="output_filename"):
        reliability.export_blinded_coder_workbook(str(proj))

    assert sheet.read_bytes() == filled
    assert reliability.compute_interrater_reliability(str(proj))["metrics"]["Paradigm_Cluster"]["n"] == 6

    # A second round is still possible under another name
    second = reliability.export_blinded_coder_workbook(str(proj), output_filename="Coder2_Round2.xlsx")
    assert Path(second["blinded_workbook_path"]).name == "Coder2_Round2.xlsx"
    assert sheet.read_bytes() == filled


@pytest.mark.parametrize("master", ["Extraction_Matrix.xlsx", "Search_Log.xlsx"])
def test_blinded_export_never_replaces_the_master_workbooks(tmp_path: Path, master: str) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "title": "T"}])
    path = proj / "03_Extraction_Coding" / master
    before = path.read_bytes()

    with pytest.raises(FileExistsError):
        reliability.export_blinded_coder_workbook(str(proj), output_filename=master)

    assert path.read_bytes() == before


# =============================================================================
# Stage 2: download file names
# =============================================================================


@pytest.mark.parametrize("record_id", ["../../outside/x", "..\\..\\outside\\x", "C:/outside/x", "/outside/x"])
def test_download_filename_never_contains_path_separators(tmp_path: Path, record_id: str) -> None:
    name = acquisition.build_safe_filename(record_id, "Smith, J.", "2020", "Some Title")
    assert not set(name) & set('\\/:*?"<>|')
    assert (tmp_path / name).resolve().parent == tmp_path.resolve()


def test_download_filename_keeps_distinct_ids_distinct_and_plain_ids_unchanged() -> None:
    assert acquisition.build_safe_filename("R0001", "Smith, J.", "2020", "Some Title") == (
        "R0001_Smith (2020) - Some Title.pdf"
    )
    assert acquisition.build_safe_filename("10.1/ab", "", "", "T") != acquisition.build_safe_filename(
        "10.1a/b", "", "", "T"
    )


# =============================================================================
# Stage 4: partial study updates
# =============================================================================


def test_partial_study_update_keeps_unsent_columns(tmp_path: Path, synthetic_studies: list[dict[str, str]]) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)
    before = _rows(proj, "extraction_matrix_file", "sheet_matrix")

    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "title": "Corrected Title"}])

    after = _rows(proj, "extraction_matrix_file", "sheet_matrix")
    assert after[0] == {**before[0], "Title": "Corrected Title"}
    assert after[1:] == before[1:]


def test_study_update_can_still_clear_a_column_explicitly(tmp_path: Path) -> None:
    proj = tmp_path / "slr"
    _init(proj)
    coding.configure_extraction_matrix(
        str(proj), studies=[{"study_code": "S01", "title": "T", "key_findings": "wrong"}]
    )

    coding.configure_extraction_matrix(str(proj), studies=[{"study_code": "S01", "key_findings": ""}])

    row = _rows(proj, "extraction_matrix_file", "sheet_matrix")[0]
    assert row["Title"] == "T"
    assert not row["Key_Findings"]
