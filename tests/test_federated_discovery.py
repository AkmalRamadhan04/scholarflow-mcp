"""Unit & integration tests for federated scholarly discovery (OpenAlex, Crossref, SciSpace v1, Semantic Scholar)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from scholarflow_mcp.core import discovery, records, scaffold
from tests.conftest import install_mock_httpx

SCISPACE_SECRET = "sk-test-scispace-secret-999"
S2_SECRET = "sk-test-s2-secret-888"


def _clear_discovery_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "SCISPACE_API_KEY",
        "SCISPACE_BASE_URL",
        "SCISPACE_VERSION",
        "SEMANTIC_SCHOLAR_API_KEY",
        "SCHOLARFLOW_MAILTO",
        "OPENALEX_MAILTO",
    ):
        monkeypatch.delenv(var, raising=False)


def test_federated_discovery_unconfigured_skips_optional_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_discovery_env(monkeypatch)

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host in {"api.scispace.com", "api.semanticscholar.org"}:
            raise AssertionError(f"Should not call unconfigured optional host: {req.url}")
        if req.url.host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "Spatial Hedonic Valuation of Urban Transit",
                            "publication_year": 2024,
                            "doi": "https://doi.org/10.1000/transit.2024.01",
                            "cited_by_count": 12,
                            "authorships": [{"author": {"display_name": "Elena Rostova"}}],
                            "primary_location": {"source": {"display_name": "Urban Studies"}},
                            "open_access": {"oa_url": "https://oa.example.org/transit.pdf"},
                            "abstract_inverted_index": {"Spatial": [0], "valuation": [1]},
                        }
                    ]
                },
            )
        if req.url.host == "api.crossref.org":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "items": [
                            {
                                "title": ["Spatial Hedonic Valuation of Urban Transit!"],
                                "DOI": "10.1000/TRANSIT.2024.01",
                                "author": [{"family": "Rostova", "given": "Elena"}],
                                "container-title": ["Urban Studies"],
                                "published-print": {"date-parts": [[2024, 5]]},
                                "is-referenced-by-count": 15,
                            }
                        ]
                    }
                },
            )
        return httpx.Response(404)

    captured = install_mock_httpx(monkeypatch, handler)
    res = discovery.search_scholarly_literature("urban transit valuation", limit_per_source=5)
    assert res["status"] == "ok"
    assert res["sources_queried"] == ["OpenAlex", "Crossref"]
    assert res["raw_total"] == 2
    assert res["unique_count"] == 1
    assert res["duplicates_removed"] == 1
    row = res["results"][0]
    assert row["doi"] == "10.1000/transit.2024.01"
    assert row["citation_count"] == 15
    assert row["sources_matched"] == ["OpenAlex", "Crossref"]
    assert len(captured) == 2


def test_federated_discovery_scispace_s2_header_isolation_and_csv_ingest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_discovery_env(monkeypatch)
    monkeypatch.setenv("SCISPACE_API_KEY", SCISPACE_SECRET)
    monkeypatch.setenv("SCISPACE_VERSION", "2026-10-19")
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", S2_SECRET)

    def handler(req: httpx.Request) -> httpx.Response:
        # Strict Zero-Secret header isolation across hosts
        if req.url.host != "api.scispace.com":
            assert SCISPACE_SECRET not in str(dict(req.headers))
        if req.url.host != "api.semanticscholar.org":
            assert S2_SECRET not in str(dict(req.headers))

        if req.url.host == "api.scispace.com":
            assert req.headers.get("api-key") == SCISPACE_SECRET
            assert req.headers.get("scispace-version") == "2026-10-19"
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "total": 2,
                    "data": [
                        {
                            "id": "p_1",
                            "title": "PRISMA 2020 Statement for Systematic Reviews",
                            "doi": "10.1136/bmj.n71",
                            "year": 2021,
                            "citation_count": 4200,
                            "tldr": "Updated reporting guideline for systematic reviews.",
                            "abstract": "The PRISMA 2020 statement replaces the 2009 guideline.",
                            "open_access_url": "https://www.bmj.com/content/bmj/372/bmj.n71.full.pdf",
                            "authors": {"object": "list", "data": [{"name": "Page, Matthew J."}], "total": 1},
                            "journal": {"object": "journal", "name": "BMJ"},
                        },
                        {
                            "id": "p_2",
                            "title": "SPAR-4-SLR Protocol for Scientific Reviews",
                            "doi": "10.1111/ijcs.12695",
                            "year": 2021,
                            "citation_count": 1100,
                            "tldr": "Assembling, Arranging, and Assessing framework.",
                            "authors": {"object": "list", "data": [{"name": "Paul, Justin"}], "total": 1},
                            "journal": {"object": "journal", "name": "International Journal of Consumer Studies"},
                        },
                    ],
                },
            )
        if req.url.host == "api.semanticscholar.org":
            assert req.headers.get("x-api-key") == S2_SECRET
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "title": "PRISMA 2020 statement for systematic reviews",
                            "year": 2021,
                            "venue": "BMJ",
                            "citationCount": 4300,
                            "externalIds": {"DOI": "10.1136/BMJ.N71"},
                            "authors": [{"name": "Matthew J. Page"}],
                            "tldr": {"text": "PRISMA 2020 guideline."},
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"results": [], "message": {"items": []}})

    install_mock_httpx(monkeypatch, handler)
    proj = tmp_path / "slr_disc"
    scaffold.init_research_project(str(proj), "Discovery Ingest Test", language="en")

    res = discovery.search_scholarly_literature(
        "PRISMA SPAR-4-SLR",
        limit_per_source=5,
        year_from=2020,
        project_dir=str(proj),
    )
    assert SCISPACE_SECRET not in str(res)
    assert S2_SECRET not in str(res)
    assert res["unique_count"] == 2
    assert res["exported_csv_path"] is not None
    assert Path(res["exported_csv_path"]).is_file()

    # Verify exported CSV ingests cleanly into Stage 1 Search_Log.xlsx
    ing = records.ingest_and_deduplicate_exports(
        str(proj),
        [{"path": res["exported_csv_path"], "pathway": "pathway_2_secondary_db", "source_db": "Federated"}],
    )
    assert ing["unique_records_total"] == 2
