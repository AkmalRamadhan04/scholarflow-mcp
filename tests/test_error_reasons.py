"""A client must read why a tool stopped. mcp 2 hides the text of every error that is not a ToolError."""

import asyncio
import importlib.metadata
import json
from pathlib import Path

import openpyxl
import pytest

from scholarflow_mcp import server

MCP_2 = int(importlib.metadata.version("mcp").split(".")[0]) >= 2
SHEET = "Flow_Reconciliation"


def _call(tool: str, **arguments) -> str:
    return asyncio.run(server.mcp.call_tool(tool, arguments))


def _reason(tool: str, **arguments) -> str:
    with pytest.raises(server.ToolError) as caught:
        _call(tool, **arguments)
    return str(caught.value)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "review"
    server.init_research_project(project_dir=str(root), project_title="Synthetic review")
    return root


@pytest.fixture
def export(tmp_path: Path) -> list[dict[str, str]]:
    path = tmp_path / "scopus.csv"
    path.write_text("Title,Year\nA synthetic study,2020\n", encoding="utf-8")
    return [{"path": str(path), "pathway": "pathway_1_primary_db", "source_db": "Scopus"}]


def _log(project: Path) -> Path:
    return next(project.rglob("Search_Log.xlsx"))


@pytest.mark.parametrize(
    "tool",
    [
        "get_project_status",
        "build_manual_download_queue",
        "generate_slr_figures",
        "sync_manuscript_snapshot",
        "run_four_way_integrity_audit",
        "export_blinded_coder_workbook",
        "compute_interrater_reliability",
        "configure_extraction_matrix",
    ],
)
def test_missing_project_says_what_to_run_first(tool: str, tmp_path: Path) -> None:
    assert "Run `init_research_project` first" in _reason(tool, project_dir=str(tmp_path / "none"))


def test_screening_names_the_missing_permission_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ADAPTION_API_KEY", raising=False)
    records = [{"title": "A synthetic study", "abstract": "Text."}]
    tool = "run_multi_agent_blinded_screening"
    assert "allow_external_api=True" in _reason(tool, candidates=records)
    assert "ADAPTION_API_KEY is not set" in _reason(tool, candidates=records, allow_external_api=True)


def test_formula_in_flow_sheet_names_the_cell(project: Path, export: list[dict[str, str]]) -> None:
    book = openpyxl.load_workbook(_log(project))
    book[SHEET]["C2"] = "=1+1"
    book.save(_log(project))
    reason = _reason(
        "ingest_and_deduplicate_exports", project_dir=str(project), export_files=export, reset_existing=False
    )
    assert "C2" in reason and "=1+1" in reason


def test_renamed_sheet_is_named(project: Path, export: list[dict[str, str]]) -> None:
    book = openpyxl.load_workbook(_log(project))
    book[SHEET].title = "My counts"
    book.save(_log(project))
    reason = _reason("ingest_and_deduplicate_exports", project_dir=str(project), export_files=export)
    assert SHEET in reason and "renamed" in reason


def test_damaged_workbook_is_explained(project: Path) -> None:
    _log(project).write_bytes(b"not a workbook")
    assert "damaged or not an .xlsx file" in _reason("get_project_status", project_dir=str(project))


def test_open_workbook_says_to_close_it(
    project: Path, export: list[dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked(self: openpyxl.Workbook, filename: object) -> None:
        raise PermissionError(13, "Permission denied", str(filename))

    monkeypatch.setattr(openpyxl.Workbook, "save", locked)
    reason = _reason("ingest_and_deduplicate_exports", project_dir=str(project), export_files=export)
    assert "Search_Log.xlsx" in reason and "open in Excel" in reason


@pytest.mark.parametrize("text", ["project_title: [a\n b: :", "- a\n- b\n", "just a sentence"])
def test_broken_settings_file_is_named(project: Path, text: str) -> None:
    (project / "scholarflow.yaml").write_text(text, encoding="utf-8")
    assert "scholarflow.yaml" in _reason("get_project_status", project_dir=str(project))


def test_missing_item_fields_are_named(project: Path, export: list[dict[str, str]]) -> None:
    before = _log(project).read_bytes()
    wrong_key = [export[0], {"file_path": export[0]["path"]}]
    assert "`path`" in _reason("ingest_and_deduplicate_exports", project_dir=str(project), export_files=wrong_key)
    assert _log(project).read_bytes() == before
    assert "`source_filename`" in _reason(
        "route_corpus_files", project_dir=str(project), decisions=[{"destination": "background"}]
    )


@pytest.mark.skipif(not MCP_2, reason="mcp 1 shows the text of every error")
def test_text_of_an_unexpected_error_stays_on_the_server(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Such a text can quote a request, for example httpx with "Illegal header value b'Bearer ...'"."""

    def crash(**_: object) -> None:
        raise RuntimeError("Illegal header value b'Bearer made-up-key'")

    monkeypatch.setattr(server.audit, "run_four_way_integrity_audit", crash)
    reason = _reason("run_four_way_integrity_audit", project_dir=str(project))
    assert "run_four_way_integrity_audit" in reason and "Bearer" not in reason


def test_every_tool_passes_its_reasons_on() -> None:
    source = Path(server.__file__).read_text(encoding="utf-8")
    assert source.count("\n@_tool\n") == len(asyncio.run(server.mcp.list_tools())) == 16
    assert "\n@mcp.tool" not in source


def test_successful_call_is_unchanged(project: Path) -> None:
    result = _call("get_project_status", project_dir=str(project))
    blocks = result.content if hasattr(result, "content") else result[0] if isinstance(result, tuple) else result
    assert json.loads(blocks[0].text) == json.loads(server.get_project_status(project_dir=str(project)))
