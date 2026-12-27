"""Results must say when a choice was ignored or a count, workbook, or queue entry needs a second look."""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest

from scholarflow_mcp import server
from scholarflow_mcp.core import coding, records, reliability, scaffold, screening
from tests.conftest import install_mock_httpx


@pytest.fixture
def proj(tmp_path: Path) -> Path:
    root = tmp_path / "slr"
    scaffold.init_research_project(str(root), "Warning SLR")
    return root


# =============================================================================
# Stage 0: arguments ignored on an existing project
# =============================================================================


def test_reinit_lists_the_arguments_it_ignored(tmp_path: Path) -> None:
    root = str(tmp_path / "slr")
    scaffold.init_research_project(root, "Old title", language="id", clusters=["A"])

    res = scaffold.init_research_project(
        root, "New title", language="EN", framework="prisma2020", clusters=["A", "B"], include_ado_tcm=False
    )

    assert res["ignored_arguments"] == {
        "project_title": {"requested": "New title", "saved": "Old title"},
        "language": {"requested": "en", "saved": "id"},
        "framework": {"requested": "prisma2020", "saved": "spar4slr"},
        "clusters": {"requested": ["A", "B"], "saved": ["A"]},
        "include_ado_tcm": {"requested": False, "saved": True},
    }
    for name in res["ignored_arguments"]:
        assert name in res["warning"]


def test_reinit_does_not_warn_about_arguments_that_were_not_given_or_match(tmp_path: Path) -> None:
    """An omitted language must not be reported as a request to switch an Indonesian project to English."""
    root = str(tmp_path / "slr")
    given: dict[str, Any] = {"language": "id", "framework": "prisma2020", "authors": ["Sari"]}
    first = scaffold.init_research_project(root, "Judul ", include_ado_tcm=False, **given)

    omitted = scaffold.init_research_project(root, "Judul")
    repeated = scaffold.init_research_project(root, " Judul ", **given)

    for res in (first, omitted, repeated):
        assert res["ignored_arguments"] == {}
        assert "warning" not in res


def test_new_project_defaults_are_unchanged(tmp_path: Path) -> None:
    res = scaffold.init_research_project(str(tmp_path / "slr"), "Title")

    assert (res["language"], res["framework"]) == ("en", "spar4slr")
    assert "include_ado_tcm: true" in (tmp_path / "slr" / "scholarflow.yaml").read_text(encoding="utf-8")


def test_init_tool_and_core_share_the_same_signature() -> None:
    """The MCP tool must pass "not given" through, otherwise its own defaults look like requests."""

    def defaults(func: Any) -> dict[str, Any]:
        return {name: p.default for name, p in inspect.signature(func).parameters.items()}

    assert defaults(server.init_research_project) == defaults(scaffold.init_research_project)


# =============================================================================
# Stage 1a: same title counted more than once
# =============================================================================


def _csv(path: Path, *rows: str) -> dict[str, str]:
    path.write_text("Title,Authors,Year,DOI\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return {"path": str(path)}


def test_import_always_lists_records_that_share_a_title(proj: Path, tmp_path: Path) -> None:
    export = _csv(
        tmp_path / "a.csv",
        "Urban Parks,Smith,2023,10.1/preprint",
        "Something else,Lee,2024,10.1/else",
        "Urban parks.,Smith,2024,10.1/journal",
    )

    res = records.ingest_and_deduplicate_exports(str(proj), [export])

    assert res["unique_records_total"] == 3
    assert res["same_title_records"] == [
        {
            "title": "Urban Parks",
            "records": [
                {"record_id": "R0001", "year": "2023", "doi": "10.1/preprint"},
                {"record_id": "R0003", "year": "2024", "doi": "10.1/journal"},
            ],
        }
    ]
    assert "same_title_records" in res["warning"]


def test_incremental_import_compares_titles_with_the_log_but_does_not_repeat_old_groups(
    proj: Path, tmp_path: Path
) -> None:
    old = _csv(
        tmp_path / "a.csv",
        "Editorial,A,2023,10.1/a",
        "Editorial,B,2024,10.1/b",
        "Urban Parks,Smith,2023,10.1/preprint",
    )
    new = _csv(tmp_path / "b.csv", "Urban Parks,Smith,2024,10.1/journal")
    records.ingest_and_deduplicate_exports(str(proj), [old])

    res = records.ingest_and_deduplicate_exports(str(proj), [new], reset_existing=False)

    assert [[r["record_id"] for r in g["records"]] for g in res["same_title_records"]] == [["R0003", "R0004"]]


def test_import_without_shared_titles_has_no_warning(proj: Path, tmp_path: Path) -> None:
    export = _csv(tmp_path / "a.csv", "One,A,2024,10.1/a", "One,A,2024,10.1/a", "Two,B,2024,10.1/b")

    res = records.ingest_and_deduplicate_exports(str(proj), [export])

    assert (res["duplicates_removed"], res["same_title_records"]) == (1, [])
    assert "warning" not in res


# =============================================================================
# Stage 5: which co-coder workbook is scored
# =============================================================================


def _rate(workbook: str, cluster: str) -> None:
    wb = openpyxl.load_workbook(workbook)
    ws = wb["Blinded_Coding_Sheet"]
    for row in range(2, ws.max_row + 1):
        ws.cell(row, 8).value = cluster
    wb.save(workbook)


def test_reliability_warns_when_another_coder_workbook_was_not_scored(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)
    first = reliability.export_blinded_coder_workbook(str(proj))
    second = reliability.export_blinded_coder_workbook(str(proj), output_filename="round2/Coder2.xlsx")
    path1, path2 = first["blinded_workbook_path"], second["blinded_workbook_path"]
    _rate(path1, "X")
    _rate(path2, "Y")

    default = reliability.compute_interrater_reliability(str(proj))
    explicit = reliability.compute_interrater_reliability(str(proj), coder2_workbook_path=path2)

    assert default["coder2_workbook_path"] == path1
    assert default["other_coder2_workbooks"] == [path2]
    assert "coder2_workbook_path" in default["warning"]
    assert explicit["coder2_workbook_path"] == path2
    assert explicit["disagreements"][0]["coder2"] == "Y"
    assert "warning" not in explicit


def test_export_under_a_custom_name_says_how_to_score_it(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)

    first = reliability.export_blinded_coder_workbook(str(proj))
    second = reliability.export_blinded_coder_workbook(str(proj), output_filename="Round2.xlsx")

    assert "next_step" not in first
    assert "coder2_workbook_path" in second["next_step"]
    assert second["blinded_workbook_path"] in second["next_step"]
    with pytest.raises(FileExistsError, match="coder2_workbook_path"):
        reliability.export_blinded_coder_workbook(str(proj))


def test_reliability_ignores_files_that_are_not_coder_workbooks(
    proj: Path, synthetic_studies: list[dict[str, str]]
) -> None:
    """The master workbooks, Excel lock files and unreadable files must not warn or fail."""
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies)
    default = Path(reliability.export_blinded_coder_workbook(str(proj))["blinded_workbook_path"])
    default.with_name("~$Coder2.xlsx").write_bytes(b"lock")
    default.with_name("broken.xlsx").write_bytes(b"not a workbook")

    res = reliability.compute_interrater_reliability(str(proj))

    assert res["other_coder2_workbooks"] == []
    assert "warning" not in res


# =============================================================================
# Stage 1c: why a record is in the review queue
# =============================================================================


def _screen(monkeypatch: pytest.MonkeyPatch, *confidences: str, **kwargs: Any) -> dict[str, Any]:
    """Screen one record; each model call answers INCLUDE with the next confidence field."""
    monkeypatch.setenv("ADAPTION_API_KEY", "sk-test-adaption")
    monkeypatch.delenv("ADAPTION_BASE_URL", raising=False)
    replies = iter(confidences)

    def handler(_request: httpx.Request) -> httpx.Response:
        content = f'{{"decision": "INCLUDE", {next(replies)} "rationale": "ok"}}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    install_mock_httpx(monkeypatch, handler)
    return screening.run_multi_agent_blinded_screening(
        candidates=[{"record_id": "R0001", "title": "Urban Parks"}], allow_external_api=True, **kwargs
    )


@pytest.mark.parametrize("missing", ["", '"confidence": null,', '"confidence": "high",', '"confidence": NaN,'])
def test_queue_says_when_the_model_gave_no_usable_confidence(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    res = _screen(monkeypatch, '"confidence": 0.95,', missing)

    assert "confidence_missing_or_invalid" in res["human_review_queue"][0]["reasons"]
    result = res["results"][0]
    assert (result["coder_a"]["confidence_reported"], result["coder_b"]["confidence_reported"]) == (True, False)


def test_low_but_reported_confidence_has_no_missing_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _screen(monkeypatch, '"confidence": 0.95,', '"confidence": 0.0,')

    assert res["human_review_queue"][0]["reasons"] == ["confidence_below_0.80"]


def test_missing_confidence_is_reviewed_even_with_a_zero_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    res = _screen(monkeypatch, "", "", confidence_review_threshold=0.0)

    assert res["human_review_queue"][0]["reasons"] == ["confidence_missing_or_invalid"]


# =============================================================================
# MCP output
# =============================================================================


def test_warnings_reach_the_mcp_client(tmp_path: Path) -> None:
    root = str(tmp_path / "slr")
    server.init_research_project(root, "Old title")

    payload = json.loads(server.init_research_project(root, "New title"))

    assert list(payload["ignored_arguments"]) == ["project_title"]
    assert re.search(r"scholarflow\.yaml", payload["warning"])
