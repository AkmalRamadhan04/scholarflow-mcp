"""Regressions for the problems found in the code review of 0.3.0 (synthetic data, mocked model replies)."""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
from docx import Document

from scholarflow_mcp.config import ProjectConfig
from scholarflow_mcp.core import (
    acquisition,
    audit,
    coding,
    corpus,
    records,
    reliability,
    scaffold,
    screening,
)
from tests.conftest import create_valid_pdf, install_mock_httpx

INCLUDE = {"decision": "INCLUDE", "confidence": 0.95, "rationale": "ok"}
EXCLUDE = {"decision": "EXCLUDE", "exclusion_code": "E1", "confidence": 0.95, "rationale": "no"}


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    root = tmp_path / "slr"
    scaffold.init_research_project(str(root), "Review Findings")
    return root


def _path(proj: Path, key: str) -> Path:
    return ProjectConfig.load(proj).resolve_path(proj, key)


def _sheet(proj: Path, file_key: str, sheet_key: str) -> tuple[Path, Any, Any]:
    path = _path(proj, file_key)
    wb = openpyxl.load_workbook(path)
    return path, wb, wb[getattr(ProjectConfig.load(proj).preset(), sheet_key)]


# =============================================================================
# Stage 1c: verdicts in a model reply
# =============================================================================


def _replies(monkeypatch: pytest.MonkeyPatch, reply: Any) -> None:
    """Answer every model call with `reply`: a body, or a function of the prompt that returns one."""
    monkeypatch.setenv("ADAPTION_API_KEY", "sk-test-adaption")
    monkeypatch.delenv("ADAPTION_BASE_URL", raising=False)

    def handler(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][-1]["content"]
        return httpx.Response(200, json=reply(prompt) if callable(reply) else reply)

    install_mock_httpx(monkeypatch, handler)


def _body(content: Any, finish_reason: str = "stop") -> dict[str, Any]:
    text = content if isinstance(content, str) else json.dumps(content)
    return {"choices": [{"finish_reason": finish_reason, "message": {"content": text}}]}


def _screen(candidates: list[dict[str, Any]], project: Path | None = None, **kwargs: Any) -> dict[str, Any]:
    return screening.run_multi_agent_blinded_screening(
        candidates,
        ["RQ1: x?"],
        ["y"],
        {"E1": "E1: z"},
        allow_external_api=True,
        project_dir=str(project) if project else None,
        **kwargs,
    )


def _one_verdict(monkeypatch: pytest.MonkeyPatch, content: str, finish_reason: str) -> dict[str, Any]:
    _replies(monkeypatch, _body(content, finish_reason))
    return _screen([{"record_id": "R1", "title": "Urban Parks"}])


def test_the_final_verdict_counts_not_the_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _one_verdict(monkeypatch, f"Draft: {json.dumps(INCLUDE)}\nFinal: {json.dumps(EXCLUDE)}", "stop")
    assert res["results"][0]["provisional_decision"] == "EXCLUDE"
    assert "verdict_changed_or_cut_off_within_reply" in res["human_review_queue"][0]["reasons"]


@pytest.mark.parametrize(
    "content",
    [
        json.dumps(INCLUDE),
        f"```json\n{json.dumps(INCLUDE)}\n```\nDone.",
        f"The record fits {{all}} criteria.\n{json.dumps(INCLUDE)}",
        f"Draft: {json.dumps(INCLUDE)} Checked again: {json.dumps(INCLUDE)}",
        f"Draft {json.dumps(EXCLUDE)}</think>{json.dumps(INCLUDE)}",
        f'{{"note": "schema"}} {json.dumps(INCLUDE)}',
        json.dumps({**INCLUDE, "rationale": "Studies text after </think>."}),
    ],
    ids=["plain", "fence", "prose_with_braces", "same_verdict_twice", "draft_in_reasoning", "other_object", "quoted_tag"],
)
def test_a_settled_verdict_needs_no_human(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    res = _one_verdict(monkeypatch, content, "stop")
    assert res["results"][0]["provisional_decision"] == "INCLUDE"
    assert res["human_review_queue"] == []


@pytest.mark.parametrize(
    "content",
    [
        f"Draft: {json.dumps(INCLUDE)}\nFinal answer: {{",
        f"{json.dumps(INCLUDE)} No, that is wrong: {json.dumps(EXCLUDE)} But then",
    ],
    ids=["draft_only", "changed_its_mind"],
)
def test_a_draft_in_a_cut_off_reply_is_not_a_verdict(monkeypatch: pytest.MonkeyPatch, content: str) -> None:
    res = _one_verdict(monkeypatch, content, "length")
    assert {e["reason"] for e in res["upstream_errors"]} == {"truncated_at_max_tokens"}
    assert res["rerun_record_ids"] == ["R1"]


def test_an_unclear_final_decision_does_not_fall_back_to_the_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _one_verdict(monkeypatch, f"Draft: {json.dumps(EXCLUDE)} Final: {json.dumps({'decision': 'UNCERTAIN'})}", "stop")
    assert {e["reason"] for e in res["upstream_errors"]} == {"malformed_schema"}


def test_a_verdict_followed_by_more_reasoning_goes_to_a_human(monkeypatch: pytest.MonkeyPatch) -> None:
    message = {"content": "", "reasoning_content": f"First: {json.dumps(INCLUDE)}. I still need to check"}
    _replies(monkeypatch, {"choices": [{"finish_reason": "stop", "message": message}]})
    res = _screen([{"record_id": "R1", "title": "Urban Parks"}])
    assert res["human_review_queue"][0]["reasons"] == ["verdict_changed_or_cut_off_within_reply"]


def test_a_verdict_in_reasoning_that_never_ended_goes_to_a_human(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _one_verdict(monkeypatch, f"<think>Draft: {json.dumps(INCLUDE)}", "stop")
    assert res["human_review_queue"][0]["reasons"] == ["verdict_changed_or_cut_off_within_reply"]


def test_a_reply_cut_off_after_its_verdict_goes_to_a_human(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _one_verdict(monkeypatch, f"{json.dumps(INCLUDE)} However, the sample", "length")
    assert res["results"][0]["provisional_decision"] == "INCLUDE"
    assert res["human_review_queue"][0]["reasons"] == ["verdict_changed_or_cut_off_within_reply"]


@pytest.mark.parametrize(
    "odd",
    [{"choices": [None]}, {"choices": [{"message": "hello"}]}, {"choices": "none"}, ["x"], None, _body({"decision": "MAYBE"})],
    ids=["null_choice", "text_message", "text_choices", "list_body", "null_body", "invalid_decision"],
)
def test_one_odd_reply_costs_one_record_not_the_run(
    proj: Path, monkeypatch: pytest.MonkeyPatch, odd: Any
) -> None:
    _replies(monkeypatch, lambda prompt: odd if "Title: Second" in prompt else _body(INCLUDE))
    res = _screen([{"record_id": f"R{i}", "title": t} for i, t in enumerate(("First", "Second", "Third"))], proj)
    assert [r["provisional_decision"] for r in res["results"]] == ["INCLUDE", "NEEDS_HUMAN_REVIEW", "INCLUDE"]
    assert res["rerun_record_ids"] == ["R1"]
    assert Path(res["report_path"]).exists()


def test_a_huge_confidence_number_goes_to_a_human(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _one_verdict(monkeypatch, f'{{"decision": "INCLUDE", "confidence": 1{"0" * 400}}}', "stop")
    assert "confidence_missing_or_invalid" in res["human_review_queue"][0]["reasons"]


# =============================================================================
# Stage 1c: records without an ID & the combined report
# =============================================================================


def test_rerun_without_record_ids_fills_in_the_failed_record(
    proj: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidates = [{"title": t, "year": 2024, "abstract": "a"} for t in ("First", "Second", "Third")]
    _replies(monkeypatch, lambda prompt: _body("no json" if "Title: Second" in prompt else INCLUDE))
    first = _screen(candidates, proj)
    assert first["rerun_record_ids"] == [first["results"][1]["record_id"]]

    _replies(monkeypatch, _body(INCLUDE))
    combined = _screen([candidates[1]], proj)["combined"]

    assert combined["summary"]["total_records"] == combined["summary"]["provisional_included_count"] == 3
    assert combined["rerun_record_ids"] == []


def test_two_titles_under_one_doi_are_counted_and_pointed_out(
    proj: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Conference abstracts may share the DOI of their supplement. A corrected title looks the same."""
    _replies(monkeypatch, _body(INCLUDE))
    res = _screen([{"title": t, "doi": "10.1/supplement"} for t in ("Abstract A", "Abstract B")], proj)
    assert res["combined"]["summary"]["total_records"] == 2
    assert "stand for different titles" in res["warning"]


@pytest.mark.parametrize("field", ["doi", "abstract", "venue"])
def test_records_with_the_same_title_and_no_id_stay_apart(
    proj: Path, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    _replies(monkeypatch, _body(INCLUDE))
    _screen([{"title": "Editorial", field: "10.1/a"}], proj)
    res = _screen([{"title": "Editorial", field: "10.1/b"}], proj)
    assert res["combined"]["summary"]["total_records"] == 2
    assert "warning" not in res


def test_given_ids_are_kept_and_a_doi_gives_one_id_in_any_notation() -> None:
    assert screening._record_id_of({"record_id": " R7 "}) == "R7"
    assert screening._record_id_of({"study_code": "S01"}) == "S01"
    ids = {screening._record_id_of({"title": t, "doi": d}) for t, d in (("A", "10.1/X"), ("B", "https://doi.org/10.1/x"))}
    assert len(ids) == 1


def test_a_moved_report_does_not_change_the_first_verdict(proj: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _replies(monkeypatch, _body(INCLUDE))
    for i in (1, 2, 3):
        res = _screen([{"record_id": f"R{i}", "title": f"Study {i}"}], proj)
    folder = Path(res["report_path"]).parent
    (folder / "archive").mkdir()
    shutil.move(str(folder / "multi_agent_screening_report_2.json"), str(folder / "archive"))

    _replies(monkeypatch, _body(EXCLUDE))
    again = _screen([{"record_id": "R3", "title": "Study 3"}], proj)

    assert Path(again["report_path"]).name == "multi_agent_screening_report_4.json"
    assert again["combined"]["summary"]["provisional_included_count"] == 2


@pytest.mark.parametrize("missing", ["provisional_decision", "requires_human_confirmation", "coder_a", "valid_decision"])
def test_an_incomplete_saved_report_is_named_instead_of_failing_the_run(
    proj: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    _replies(monkeypatch, _body(INCLUDE))
    path = Path(_screen([{"record_id": "R1", "title": "Old"}], proj)["report_path"])
    saved = json.loads(path.read_text(encoding="utf-8"))
    if missing == "valid_decision":
        saved["results"][0]["provisional_decision"] = "INLCUDE"
    else:
        del saved["results"][0][missing]
    path.write_text(json.dumps(saved), encoding="utf-8")

    res = _screen([{"record_id": "R2", "title": "New"}], proj)

    assert res["combined"]["unreadable_reports"] == [path.name]
    assert "cannot be read" in res["warning"]


def test_batches_with_different_thresholds_are_pointed_out(
    proj: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _replies(monkeypatch, _body({**INCLUDE, "confidence": 0.7}))
    first = _screen([{"record_id": "R1", "title": "a"}], proj, confidence_review_threshold=0.8)
    assert first["confidence_review_threshold"] == 0.8
    assert "warning" not in first

    res = _screen([{"record_id": "R2", "title": "b"}], proj, confidence_review_threshold=0.5)
    assert res["combined"]["confidence_review_thresholds"] == [0.5, 0.8]
    assert "confidence_review_threshold" in res["warning"]


# =============================================================================
# Stage 1a/1b: import & flow counts
# =============================================================================


def _export(proj: Path, name: str, *rows: tuple[str, str, str]) -> list[dict[str, str]]:
    """Write a CSV export with (title, year, DOI) rows."""
    path = proj / name
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Authors", "Title", "Year", "Source title", "DOI"])
        writer.writerows(["Li, W.", title, year, "J", doi] for title, year, doi in rows)
    return [{"path": str(path)}]


@pytest.mark.parametrize(
    ("titles", "unique"),
    [
        (("基于COVID-19的疫苗研究", "COVID-19心理健康调查"), 2),
        (("肺癌 2024", "乳癌 2024"), 2),
        (("基于深度学习的研究", "基于深度学习的研究"), 1),
        (("Évaluation de la qualité", "Evaluation de la qualite"), 1),
        (("Urban Parks: a review", "URBAN PARKS - A Review."), 1),
        (("ＣＯＶＩＤ in cities", "COVID in cities"), 1),
        (("किताब", "कताब"), 2),
    ],
    ids=["chinese_shared_word", "chinese_shared_year", "chinese_same", "accents", "punctuation", "full_width", "hindi"],
)
def test_titles_of_every_script_are_compared_in_full(proj: Path, titles: tuple[str, str], unique: int) -> None:
    res = records.ingest_and_deduplicate_exports(str(proj), _export(proj, "a.csv", *((t, "2024", "") for t in titles)))
    assert res["unique_records_total"] == unique


@pytest.mark.parametrize("same_import", [True, False])
def test_a_duplicate_passes_its_doi_to_the_kept_record(proj: Path, same_import: bool) -> None:
    without, with_doi = ("Coastal erosion", "2024", ""), ("Coastal erosion", "2024", "10.1234/erosion")
    if same_import:
        records.ingest_and_deduplicate_exports(str(proj), _export(proj, "a.csv", without, with_doi))
    else:
        records.ingest_and_deduplicate_exports(str(proj), _export(proj, "a.csv", without))
        records.ingest_and_deduplicate_exports(str(proj), _export(proj, "b.csv", with_doi), reset_existing=False)

    _, _, ws = _sheet(proj, "search_log_file", "sheet_candidates")
    assert [row[7] for row in ws.iter_rows(min_row=2, values_only=True)] == ["10.1234/erosion"]

    later = _export(proj, "c.csv", ("Coastal erosion on sandy beaches", "2025", "10.1234/erosion"))
    res = records.ingest_and_deduplicate_exports(str(proj), later, reset_existing=False)
    assert (res["unique_records_total"], res["duplicates_removed"]) == (0, 1)


def test_a_doi_is_not_passed_on_between_different_authors(proj: Path) -> None:
    export = _export(proj, "a.csv", ("Introduction", "2024", ""), ("Introduction", "2024", "10.1/rao"))
    path = Path(export[0]["path"])
    path.write_text(path.read_text(encoding="utf-8")[::-1].replace(".W ,iL", ".B ,oaR", 1)[::-1], encoding="utf-8")
    records.ingest_and_deduplicate_exports(str(proj), export)
    _, _, ws = _sheet(proj, "search_log_file", "sheet_candidates")
    assert [(r[3], r[7]) for r in ws.iter_rows(min_row=2, values_only=True)] == [("Li, W.", None)]


def test_first_family_name_in_the_usual_export_styles() -> None:
    names = ("Li, W.; Chen, L.", "Li W., Chen L.", "Wei Li", "Wei Li and Lan Chen", "Li W", "Santos, Maria", "", None)
    assert [records._first_family_name(n) for n in names] == ["li"] * 5 + ["santos", "", ""]


def test_a_formula_in_the_flow_sheet_is_explained_and_nothing_is_saved(proj: Path) -> None:
    path, wb, ws = _sheet(proj, "search_log_file", "sheet_flow")
    row = next(r for r in range(2, ws.max_row + 1) if ws.cell(r, 1).value == "pathway_1_primary_db")
    ws.cell(row, 3).value = "=SUM(2,3)"
    wb.save(path)
    before = path.read_bytes()

    with pytest.raises(ValueError, match=rf"Cell C{row} .*not a formula"):
        records.reconcile_flow_counts(str(proj), counts_override={"excluded_fulltext": 3})
    with pytest.raises(ValueError, match=rf"Cell C{row} .*not a formula"):
        records.ingest_and_deduplicate_exports(
            str(proj), _export(proj, "a.csv", ("New", "2024", "")), reset_existing=False
        )
    assert path.read_bytes() == before

    ws.cell(row, 3).value = 0.5
    wb.save(path)
    with pytest.raises(ValueError, match="whole number"):
        records.reconcile_flow_counts(str(proj))

    records.reconcile_flow_counts(str(proj), counts_override={"pathway_1_primary_db": 5})
    assert records.reconcile_flow_counts(str(proj))["counts"]["pathway_1_primary_db"] == 5


# =============================================================================
# Stages 4 & 5: matrix, excluded list & reliability
# =============================================================================


def test_a_failed_configuration_changes_nothing(proj: Path) -> None:
    files = [_path(proj, "extraction_matrix_file"), proj / "scholarflow.yaml"]
    before = [f.read_bytes() for f in files]
    with pytest.raises(ValueError, match="study_code"):
        coding.configure_extraction_matrix(str(proj), clusters=["New"], studies=[{"title": "No code"}])
    assert [f.read_bytes() for f in files] == before


def test_a_workbook_open_in_excel_does_not_change_the_settings(proj: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = (proj / "scholarflow.yaml").read_bytes()

    def locked(*_args: Any) -> None:
        raise PermissionError("open in Excel")

    monkeypatch.setattr(openpyxl.Workbook, "save", locked)
    with pytest.raises(PermissionError):
        coding.configure_extraction_matrix(str(proj), clusters=["New"])
    assert (proj / "scholarflow.yaml").read_bytes() == before


def test_excluded_studies_without_an_id_are_counted_by_tool_and_audit(proj: Path) -> None:
    excluded = [{"title": t, "exclusion_code": "E1"} for t in ("Pilot A", "Pilot B")]
    assert coding.configure_extraction_matrix(str(proj), excluded_studies=excluded)["total_excluded_fulltext"] == 2
    records.reconcile_flow_counts(str(proj), counts_override={"excluded_fulltext": 2})
    assert _check(proj, "D3_07_excluded_ft_matches_flow")["passed"] is True


def test_excluded_list_ignores_empty_templates_and_placeholder_ids(proj: Path) -> None:
    path, wb, ws = _sheet(proj, "extraction_matrix_file", "sheet_excluded_ft")
    ws.cell(2, 6).value = "E1"
    wb.save(path)
    study = {"title": "Pilot", "doi": "10.1/a", "exclusion_code": "E1"}
    coding.configure_extraction_matrix(str(proj), excluded_studies=[{**study, "record_id": "-"}])
    res = coding.configure_extraction_matrix(str(proj), excluded_studies=[study])
    assert res["total_excluded_fulltext"] == 1


@pytest.mark.parametrize("study", [{"doi": "10.1/a", "title": "Pilot"}, {"title": "Pilot", "year": "2020"}])
def test_an_excluded_study_without_an_id_can_be_corrected(proj: Path, study: dict[str, str]) -> None:
    for reason in ("Typo", "No full text"):
        res = coding.configure_extraction_matrix(str(proj), excluded_studies=[{**study, "reason_detail": reason}])
    assert res["total_excluded_fulltext"] == 1
    _, _, ws = _sheet(proj, "extraction_matrix_file", "sheet_excluded_ft")
    assert ws.cell(ws.max_row, 7).value == "No full text"


def test_zero_is_a_study_code_and_a_rating(proj: Path) -> None:
    res = coding.configure_extraction_matrix(str(proj), studies=[{"study_code": 0, "title": "Pilot"}])
    assert "validation_warnings" in res
    assert [reliability._rating(v) for v in (0, "0", None, " ")] == ["0", "0", "", ""]


def test_a_blank_coder1_rating_is_missing_not_a_disagreement(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:3])
    path, wb, ws = _sheet(proj, "extraction_matrix_file", "sheet_matrix")
    method = [c.value for c in ws[1]].index("Method_Code") + 1
    ratings = [ws.cell(r, method).value for r in (2, 3, 4)]
    ws.cell(4, method).value = None
    wb.save(path)

    blinded = Path(reliability.export_blinded_coder_workbook(str(proj))["blinded_workbook_path"])
    wb2 = openpyxl.load_workbook(blinded)
    ws2 = wb2[reliability.BLINDED_SHEET]
    for r, rating in zip((2, 3, 4), ratings, strict=True):
        ws2.cell(r, 9).value = rating
    wb2.save(blinded)

    res = reliability.compute_interrater_reliability(str(proj), columns=["Method_Code"])
    assert (res["metrics"]["Method_Code"]["n"], res["metrics"]["Method_Code"]["percent_agreement"]) == (2, 100.0)
    assert res["disagreements"] == []
    assert res["unrated_by_coder1_codes"] == [synthetic_studies[2]["study_code"]]
    assert res["unrated_by_coder2_count"] == 0


# =============================================================================
# Stages 0, 2 & 3: scaffold, download names & routing
# =============================================================================


def test_rerun_of_init_lists_only_folders_it_created(proj: Path) -> None:
    assert scaffold.init_research_project(str(proj), "Review Findings")["created_directories"] == []
    shutil.rmtree(proj / "02_Literature" / "6_Background")
    again = scaffold.init_research_project(str(proj), "Review Findings")
    assert [Path(d).name for d in again["created_directories"]] == ["6_Background"]


def test_empty_lists_are_reported_when_they_are_not_used(tmp_path: Path) -> None:
    new = scaffold.init_research_project(str(tmp_path / "p"), "T", clusters=[], research_questions=["RQ1"])
    assert list(new["ignored_arguments"]) == ["clusters"]
    assert "defaults" in new["warning"]

    again = scaffold.init_research_project(str(tmp_path / "p"), "T", research_questions=[])
    assert again["ignored_arguments"] == {"research_questions": {"requested": [], "saved": ["RQ1"]}}


def test_init_creates_the_folder_of_a_custom_log_path(proj: Path) -> None:
    cfg = ProjectConfig.load(proj)
    cfg.paths = {**cfg.paths, "excluded_log_md": "review-logs/fulltext.md"}
    cfg.save(proj)
    res = scaffold.init_research_project(str(proj), "Review Findings")
    assert (proj / "review-logs" / "fulltext.md").exists()
    assert res["created_directories"] == ["review-logs"]


def test_ids_that_differ_only_in_a_separator_get_their_own_file() -> None:
    names = {acquisition.build_safe_filename(i, "Al", "2024", "T") for i in ("R/1", "R:1", "R_1")}
    assert len(names) == 3
    assert "R_1_Al (2024) - T.pdf" in names


def test_a_file_saved_by_an_older_version_is_not_fetched_again(
    proj: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = install_mock_httpx(monkeypatch, lambda _r: httpx.Response(404))
    old = create_valid_pdf(_path(proj, "unclassified_dir") / "10.1_ab_Al (2024) - T.pdf")
    item = {"record_id": "10.1/ab", "authors": "Al", "year": "2024", "title": "T", "url": "https://x.example/a.pdf"}
    res = acquisition.fetch_open_access_pdfs(str(proj), [item])
    assert [Path(d["file"]) for d in res["downloaded"]] == [old]
    assert captured == []


CORE = {"source_filename": "a.pdf", "destination": "core", "study_code": "S01", "authors": "Al, B.", "year": "2024"}


def _route(proj: Path, **changes: Any) -> dict[str, Any]:
    return corpus.route_corpus_files(str(proj), [{**CORE, **changes}])


@pytest.mark.parametrize(
    ("year", "name"), [("n/a", "S01_Al_na"), (None, "S01_Al_nd"), ("/", "S01_Al_nd"), (2024, "S01_Al_2024"), ("c. 2019", "S01_Al_2019"), ("[2020]", "S01_Al_2020")]
)
def test_the_year_never_makes_a_folder(proj: Path, year: Any, name: str) -> None:
    create_valid_pdf(_path(proj, "unclassified_dir") / "a.pdf")
    routed = _route(proj, year=year)["routed"][0]
    assert Path(routed["target_path"]) == Path("02_Literature", "1_Core", f"{name}.pdf")
    assert routed["reading_note_rel"] == f"Reading_Notes/{name}.md"


def test_a_missing_source_file_is_pointed_out(proj: Path) -> None:
    create_valid_pdf(_path(proj, "unclassified_dir") / "a.pdf")
    assert "warning" not in _route(proj)
    res = _route(proj, source_filename="mispelled.pdf")
    assert Path(res["sources_not_found"][0]["file"]).name == "mispelled.pdf"
    assert "mispelled.pdf" in res["warning"]


@pytest.mark.parametrize(
    ("target", "saved_as"),
    [("Alvarez2024.pdf", "S01_Alvarez2024.pdf"), ("S01_own.pdf", "S01_own.pdf"), ("S01.pdf", "S01.pdf")],
)
def test_a_chosen_file_name_passes_the_audit(
    proj: Path, synthetic_studies: list[dict[str, str]], target: str, saved_as: str
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:1])
    create_valid_pdf(_path(proj, "unclassified_dir") / "a.pdf")
    assert Path(_route(proj, target_filename=target)["routed"][0]["target_path"]).name == saved_as
    assert _check(proj, "D3_02_matrix_codes_match_core_files_1to1")["passed"] is True


def test_the_audit_accepts_study_codes_with_an_underscore(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    studies = [{**synthetic_studies[0], "study_code": c} for c in ("S_1", "S_1_b")]
    coding.configure_extraction_matrix(str(proj), studies=studies)
    for code in ("S_1", "S_1_b"):
        create_valid_pdf(_path(proj, "unclassified_dir") / "a.pdf", code)
        _route(proj, study_code=code)
    assert _check(proj, "D3_02_matrix_codes_match_core_files_1to1")["passed"] is True


def test_an_empty_manifest_gets_its_header(proj: Path) -> None:
    manifest = _path(proj, "misfiltered_manifest_csv")
    manifest.write_text("", encoding="utf-8")
    create_valid_pdf(_path(proj, "unclassified_dir") / "a.pdf")
    _route(proj, destination="misfiltered")
    lines = manifest.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "filename,original_source,reason,archived_at"
    assert len(lines) == 2


# =============================================================================
# Integrity audit: citations
# =============================================================================


def _check(proj: Path, check_id: str) -> dict[str, Any]:
    result = audit.run_four_way_integrity_audit(str(proj), save_report_json=False)
    return next(c for c in result["checks"] if c["id"] == check_id)


@pytest.mark.parametrize(
    ("prose", "reference", "cited"),
    [
        ("The river bank eroded. Rain in 2020 was heavy.", "World Bank. (2020). Report.", False),
        ("In 2020 the central bank cut rates.", "World Bank. (2020). Report.", False),
        ("Growth slowed (World Bank, 2020).", "World Bank. (2020). Report.", True),
        ("Growth slowed (World Bank, 2019, 2020a).", "World Bank. (2020). Report.", True),
        ("Cases rose (WHO, 2021).", "World Health Organization. (2021). Report.", True),
        ("Harga naik (BPS, 2021).", "Badan Pusat Statistik Kota Batam. (2021). Statistik.", True),
        ("Menurut Hadi (2004), sampel cukup.", "Sutrisno Hadi. (2004). Metodologi.", True),
        ("As Smith et al. (2020) show, parks matter.", "Smith, J., & Lee, K. (2020). Parks.", True),
        ("Smith and colleagues, in work from 2020, agree.", "Smith, J. (2020). Parks.", True),
        ("Parks matter (Smith, 2020).", "Smith J, Lee K. (2020). Parks.", True),
        ("Growth slowed (Hadi, 2001, 2004).", "Sutrisno Hadi. (2004). Metodologi.", True),
        ("Smith (2019) wrote what Jones (2020) tested.", "Smith, J. (2020). Parks.", False),
        ("Shown before (Jones, 2020; Smith, 2019).", "Smith, J. (2020). Parks.", False),
        ("Smith (2019), and later Smith (2020), agree.", "Smith, J. (2020). Parks.", True),
        ("In 2020, Smith showed that parks matter.", "Smith, J. (2020). Parks.", True),
        ("Loans grew (Asian Development Bank, 2020).", "World Bank. (2020). Report.", False),
        ("The Asian Development Bank (2020) agrees.", "World Bank. (2020). Report.", False),
        ("In the US, 2020 saw a decline.", "United States Census Bureau. (2020). Report.", False),
        ("Smithson left. Parks opened in 2020.", "Smith, J. (2020). Parks.", False),
    ],
)
def test_a_citation_needs_author_and_year_together(
    proj: Path, synthetic_studies: list[dict[str, str]], prose: str, reference: str, cited: bool
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:1])
    doc = Document()
    for text in (prose, "REFERENCES", reference):
        doc.add_paragraph(text)
    doc.save(_path(proj, "manuscript_docx_file"))
    assert _check(proj, "D4_07_references_100pct_cited_in_prose")["passed"] is cited
