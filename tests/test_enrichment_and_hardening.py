"""Mocked-HTTP unit tests & security/invariant checks for M6.1 enrichment and hardening."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import pytest

from scholarflow_mcp import server
from scholarflow_mcp.core import acquisition, bibliography, coding, records, scaffold
from tests.conftest import create_valid_pdf_bytes, install_mock_httpx

SENTINEL_SECRETS = (
    "sk-test-jina-secret-999",
    "sk-test-tabstack-secret-999",
    "sk-test-s2-secret-999",
    "sk-test-voyage-secret-999",
    "sk-test-cohere-secret-999",
)


def _clear_all_optional_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "JINA_API_KEY",
        "JINA_READER_BASE_URL",
        "SCHOLARFLOW_ENABLE_JINA_READER",
        "TABSTACK_API_KEY",
        "TABSTACK_BASE_URL",
        "SCHOLARFLOW_MAILTO",
        "CROSSREF_MAILTO",
        "OPENALEX_MAILTO",
        "SEMANTIC_SCHOLAR_API_KEY",
        "VOYAGE_API_KEY",
        "COHERE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


# =============================================================================
# Deliverable #1: acquisition.py (Jina Reader, Tabstack, CAPTCHA, PyMuPDF)
# =============================================================================


def test_acquisition_markdown_and_captcha_helpers() -> None:
    md = (
        "# Paper Title\n"
        "Read the [Supplemental Appendix](https://example.org/supp.html)\n"
        "Or [Download PDF](/files/paper-2024.pdf) now.\n"
    )
    url, blocked = acquisition.extract_pdf_url_from_markdown(md, "https://journal.example.org/abs/1")
    assert blocked is False
    assert url == "https://journal.example.org/files/paper-2024.pdf"

    bare_md = "Direct link: https://repo.example.org/download/study.pdf?download=1"
    url2, blocked2 = acquisition.extract_pdf_url_from_markdown(bare_md, "https://repo.example.org")
    assert blocked2 is False
    assert url2 == "https://repo.example.org/download/study.pdf?download=1"

    blocked_md = "Attention Required! | Cloudflare - Please verify you are human."
    url3, blocked3 = acquisition.extract_pdf_url_from_markdown(blocked_md, "https://repo.example.org")
    assert blocked3 is True
    assert url3 is None

    hdrs = httpx.Headers({"cf-mitigated": "challenge"})
    assert acquisition.contains_captcha_marker("ok", hdrs) is True


def test_acquisition_unconfigured_makes_zero_fallback_calls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)
    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Acq Unconfigured", language="en")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host in {"r.jina.ai", "api.tabstack.ai"}:
            raise AssertionError(f"Unexpected fallback call to {req.url}")
        if req.url.host == "api.openalex.org":
            return httpx.Response(404, json={"error": "not found"})
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body><h1>SPA Landing Page</h1></body></html>",
        )

    captured = install_mock_httpx(monkeypatch, handler)
    res = acquisition.fetch_open_access_pdfs(
        str(proj),
        [{"record_id": "R0001", "authors": "Smith, A.", "year": "2024", "title": "Paper", "url": "https://pub.example.org/paper/1"}],
    )
    assert res["downloaded_count"] == 0
    assert res["failed_count"] == 1
    assert all(r.url.host not in {"r.jina.ai", "api.tabstack.ai"} for r in captured)


def test_acquisition_jina_reader_authenticated_and_keyless_and_header_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)
    valid_pdf = create_valid_pdf_bytes("Jina Extracted OA Paper")

    # 1) Authenticated JINA_API_KEY
    proj1 = tmp_path / "slr_auth"
    scaffold.init_research_project(str(proj1), "Jina Auth", language="en")
    monkeypatch.setenv("JINA_API_KEY", "sk-test-jina-secret-999")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "r.jina.ai":
            return httpx.Response(
                200,
                headers={"content-type": "text/markdown"},
                text="# Study\n[Full Text PDF](https://pub.example.org/assets/paper.pdf)",
            )
        if req.url.host == "pub.example.org" and req.url.path == "/assets/paper.pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=valid_pdf)
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body><div id='app'>Loading...</div></body></html>",
        )

    captured = install_mock_httpx(monkeypatch, handler)
    res = acquisition.fetch_open_access_pdfs(
        str(proj1),
        [{"record_id": "R0001", "authors": "Alvarez, M.", "year": "2024", "title": "Jina Auth Study", "url": "https://pub.example.org/view/1"}],
    )
    assert res["downloaded_count"] == 1
    assert res["downloaded"][0]["extractor"] == "jina_reader"
    assert Path(res["downloaded"][0]["file"]).exists()

    jina_reqs = [r for r in captured if r.url.host == "r.jina.ai"]
    pub_reqs = [r for r in captured if r.url.host == "pub.example.org"]
    assert len(jina_reqs) == 1
    assert jina_reqs[0].headers.get("authorization") == "Bearer sk-test-jina-secret-999"
    assert all("authorization" not in r.headers for r in pub_reqs)
    assert "sk-test-jina-secret-999" not in json.dumps(res)

    # 2) Keyless opt-in via SCHOLARFLOW_ENABLE_JINA_READER=true (no Authorization header)
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("SCHOLARFLOW_ENABLE_JINA_READER", "true")
    proj2 = tmp_path / "slr_keyless"
    scaffold.init_research_project(str(proj2), "Jina Keyless", language="en")
    captured2 = install_mock_httpx(monkeypatch, handler)
    res2 = server.fetch_open_access_pdfs(
        project_dir=str(proj2),
        candidates=[{"record_id": "R0002", "authors": "Chen, L.", "year": "2024", "title": "Keyless Study", "url": "https://pub.example.org/view/2"}],
    )
    payload2 = json.loads(res2)
    assert payload2["downloaded_count"] == 1
    jina_reqs2 = [r for r in captured2 if r.url.host == "r.jina.ai"]
    assert len(jina_reqs2) == 1
    assert "authorization" not in jina_reqs2[0].headers

    # 3) Explicit use_jina_reader=True without env var
    _clear_all_optional_env(monkeypatch)
    proj3 = tmp_path / "slr_param"
    scaffold.init_research_project(str(proj3), "Jina Param", language="en")
    captured3 = install_mock_httpx(monkeypatch, handler)
    res3 = acquisition.fetch_open_access_pdfs(
        str(proj3),
        [{"record_id": "R0003", "authors": "Bhatt, R.", "year": "2024", "title": "Param Study", "url": "https://pub.example.org/view/3"}],
        use_jina_reader=True,
    )
    assert res3["downloaded_count"] == 1
    assert any(r.url.host == "r.jina.ai" for r in captured3)


def test_acquisition_tabstack_fallback_and_corrupt_pdf_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("TABSTACK_API_KEY", "sk-test-tabstack-secret-999")
    valid_pdf = create_valid_pdf_bytes("Tabstack Valid PDF")

    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Tabstack Test", language="en")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.tabstack.ai" and req.url.path == "/v1/extract/markdown":
            body = json.loads(req.content.decode("utf-8"))
            assert body == {"url": "https://pub.example.org/view/good", "content": "full", "effort": "standard"} or body["content"] == "full"
            if body["url"].endswith("/good"):
                return httpx.Response(
                    200,
                    json={
                        "url": body["url"],
                        "content": "[Download PDF](https://pub.example.org/files/good.pdf)",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "url": body["url"],
                    "content": "[Download PDF](https://pub.example.org/files/bad.pdf)",
                },
            )
        if req.url.path == "/files/good.pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=valid_pdf)
        if req.url.path == "/files/bad.pdf":
            return httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"<html>not a pdf</html>")
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            text="<html><body>SPA without meta tag</body></html>",
        )

    captured = install_mock_httpx(monkeypatch, handler)
    res = acquisition.fetch_open_access_pdfs(
        str(proj),
        [
            {"record_id": "R0001", "authors": "Good, A.", "year": "2024", "title": "Good", "url": "https://pub.example.org/view/good"},
            {"record_id": "R0002", "authors": "Bad, B.", "year": "2024", "title": "Bad", "url": "https://pub.example.org/view/bad"},
        ],
    )
    assert res["downloaded_count"] == 1
    assert res["downloaded"][0]["extractor"] == "tabstack"
    assert res["failed_count"] == 1
    assert res["failed"][0] == {"record_id": "R0002", "reason": "invalid_pdf_payload"}
    assert not (proj / "02_Literature" / "2_Unclassified" / "R0002_Bad (2024) - Bad.pdf").exists()

    ts_reqs = [r for r in captured if r.url.host == "api.tabstack.ai"]
    pub_reqs = [r for r in captured if r.url.host == "pub.example.org"]
    assert len(ts_reqs) == 2
    assert all(r.headers.get("authorization") == "Bearer sk-test-tabstack-secret-999" for r in ts_reqs)
    assert all("authorization" not in r.headers for r in pub_reqs)


def test_acquisition_captcha_fail_closed_across_200_403_r2_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("JINA_API_KEY", "sk-test-jina-secret-999")
    monkeypatch.setenv("TABSTACK_API_KEY", "sk-test-tabstack-secret-999")

    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Captcha Fail Closed", language="en")

    def handler(req: httpx.Request) -> httpx.Response:
        url_s = str(req.url)
        if req.url.host == "api.tabstack.ai":
            raise AssertionError("Tabstack must NOT be called after CAPTCHA/403 gate")
        if req.url.host == "r.jina.ai":
            if "jina-captcha" in url_s:
                return httpx.Response(200, headers={"content-type": "text/markdown"}, text="Please complete cf-turnstile")
            raise AssertionError(f"Jina must NOT be called for blocked URL: {url_s}")
        if url_s == "https://pub.example.org/gate-200":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="Please verify you are human.")
        if url_s == "https://pub.example.org/gate-403-cf":
            return httpx.Response(
                403,
                headers={"content-type": "text/html", "cf-mitigated": "challenge"},
                text="Access denied",
            )
        if url_s == "https://pub.example.org/gate-403-plain":
            return httpx.Response(403, headers={"content-type": "text/html"}, text="Forbidden")
        if url_s == "https://pub.example.org/r2-landing":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text='<html><meta name="citation_pdf_url" content="https://pub.example.org/r2-captcha.pdf"></html>',
            )
        if url_s == "https://pub.example.org/r2-captcha.pdf":
            return httpx.Response(
                200,
                headers={"content-type": "text/html"},
                text="<html><body>Cloudflare Challenge active</body></html>",
            )
        if url_s == "https://pub.example.org/jina-captcha":
            return httpx.Response(200, headers={"content-type": "text/html"}, text="<html><body>Empty SPA</body></html>")
        return httpx.Response(404)

    captured = install_mock_httpx(monkeypatch, handler)
    res = acquisition.fetch_open_access_pdfs(
        str(proj),
        [
            {"record_id": "R0001", "authors": "A", "year": "2024", "title": "T1", "url": "https://pub.example.org/gate-200"},
            {"record_id": "R0002", "authors": "B", "year": "2024", "title": "T2", "url": "https://pub.example.org/gate-403-cf"},
            {"record_id": "R0003", "authors": "C", "year": "2024", "title": "T3", "url": "https://pub.example.org/gate-403-plain"},
            {"record_id": "R0004", "authors": "D", "year": "2024", "title": "T4", "url": "https://pub.example.org/r2-landing"},
            {"record_id": "R0005", "authors": "E", "year": "2024", "title": "T5", "url": "https://pub.example.org/jina-captcha"},
        ],
    )
    assert res["downloaded_count"] == 0
    assert res["skipped_captcha_count"] == 4  # R0001, R0002, R0004, R0005
    assert res["failed_count"] == 1  # R0003 plain 403 failed without calling Jina/Tabstack
    assert res["failed"][0] == {"record_id": "R0003", "reason": "http_403"}
    assert len([r for r in captured if r.url.host == "api.tabstack.ai"]) == 0
    assert len([r for r in captured if r.url.host == "r.jina.ai"]) == 1  # only R0005


def test_acquisition_zero_secret_on_fallback_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("JINA_API_KEY", "sk-test-jina-secret-999")
    monkeypatch.setenv("TABSTACK_API_KEY", "sk-test-tabstack-secret-999")

    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Secret Guard", language="en")

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "r.jina.ai":
            return httpx.Response(500, text="Internal error")
        if req.url.host == "api.tabstack.ai":
            raise httpx.ReadTimeout("timed out", request=req)
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html>SPA</html>")

    install_mock_httpx(monkeypatch, handler)
    with caplog.at_level(logging.DEBUG):
        res = acquisition.fetch_open_access_pdfs(
            str(proj),
            [{"record_id": "R0001", "authors": "Sec, A.", "year": "2024", "title": "Sec", "url": "https://pub.example.org/x"}],
        )
    serialized = json.dumps(res)
    assert res["failed_count"] == 1
    for secret in SENTINEL_SECRETS:
        assert secret not in serialized
        assert secret not in caplog.text


# =============================================================================
# Deliverable #2: bibliography.py (mailto polite pool, S2 fallback, retry)
# =============================================================================


def test_bibliography_offline_zero_network_invariant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_studies: list[dict[str, str]]
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("SCHOLARFLOW_MAILTO", "slr@example.org")
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "sk-test-s2-secret-999")

    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Bib Offline", language="en")
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:2], replace_existing_studies=True)

    def handler(req: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Offline verify_online=False must make 0 HTTP calls, saw {req.url}")

    captured = install_mock_httpx(monkeypatch, handler)
    res = bibliography.verify_and_export_bibliography(str(proj), verify_online=False)
    assert res["online_verification_ran"] is False
    assert res["entries_exported"] == 2
    assert len(captured) == 0


def test_bibliography_unconfigured_online_and_mailto_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)

    def ok_crossref_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.crossref.org":
            return httpx.Response(200, json={"message": {"title": ["Crossref Title"]}})
        raise AssertionError(f"Unexpected host {req.url.host}")

    # 1) Unconfigured online: exact base USER_AGENT, no mailto query param
    captured1 = install_mock_httpx(monkeypatch, ok_crossref_handler)
    with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
        out1 = bibliography._verify_doi_online(client, "10.1000/test.1", retry_backoff_seconds=0.0)
    assert out1 == {"doi": "10.1000/test.1", "verified": True, "provider": "crossref", "remote_title": "Crossref Title"}
    assert len(captured1) == 1
    assert captured1[0].headers["user-agent"] == bibliography.USER_AGENT
    assert "mailto" not in dict(captured1[0].url.params)

    # 2) Mailto precedence: CROSSREF_MAILTO / OPENALEX_MAILTO > explicit mailto > SCHOLARFLOW_MAILTO
    def cr_404_oa_200_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.crossref.org":
            return httpx.Response(404)
        if req.url.host == "api.openalex.org":
            return httpx.Response(200, json={"title": "OpenAlex Title"})
        raise AssertionError(f"Unexpected host {req.url.host}")

    monkeypatch.setenv("SCHOLARFLOW_MAILTO", "global@example.org\r\n")
    monkeypatch.setenv("CROSSREF_MAILTO", " cr@example.org ")
    captured2 = install_mock_httpx(monkeypatch, cr_404_oa_200_handler)
    with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
        out2 = bibliography._verify_doi_online(
            client,
            "10.1000/test.2",
            mailto="explicit@example.org",
            retry_backoff_seconds=0.0,
        )
    assert out2["provider"] == "openalex"
    cr_req, oa_req = captured2[0], captured2[1]
    # Crossref got CROSSREF_MAILTO over explicit mailto
    assert cr_req.url.params["mailto"] == "cr@example.org"
    assert "mailto:cr@example.org" in cr_req.headers["user-agent"]
    # OpenAlex got explicit mailto over SCHOLARFLOW_MAILTO
    assert oa_req.url.params["mailto"] == "explicit@example.org"
    assert "mailto:explicit@example.org" in oa_req.headers["user-agent"]

    # 3) OPENALEX_MAILTO overrides explicit mailto too
    monkeypatch.setenv("OPENALEX_MAILTO", "oa@example.org")
    captured3 = install_mock_httpx(monkeypatch, cr_404_oa_200_handler)
    with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
        bibliography._verify_doi_online(
            client,
            "10.1000/test.3",
            mailto="explicit@example.org",
            retry_backoff_seconds=0.0,
        )
    assert captured3[1].url.params["mailto"] == "oa@example.org"


def test_bibliography_fallback_chain_s2_key_isolation_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("SCHOLARFLOW_MAILTO", "slr@example.org")
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "sk-test-s2-secret-999")

    attempts = {"cr": 0, "s2": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.crossref.org":
            attempts["cr"] += 1
            if "retry" in str(req.url) and attempts["cr"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"})
            if "retry" in str(req.url):
                return httpx.Response(200, json={"message": {"title": ["Recovered Crossref"]}})
            return httpx.Response(404)
        if req.url.host == "api.openalex.org":
            return httpx.Response(404)
        if req.url.host == "api.semanticscholar.org":
            attempts["s2"] += 1
            if "fail-all" in str(req.url):
                raise httpx.ReadTimeout("timeout", request=req)
            return httpx.Response(200, json={"title": "S2 Fallback Paper", "externalIds": {"DOI": "10.1000/s2.1"}})
        raise AssertionError(f"Unexpected host {req.url.host}")

    # Test 1: S2 fallback + header isolation (x-api-key ONLY on S2; mailto NOT leaked to S2)
    captured = install_mock_httpx(monkeypatch, handler)
    with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
        res_s2 = bibliography._verify_doi_online(client, "10.1000/s2.1", retry_backoff_seconds=0.0)
    assert res_s2 == {
        "doi": "10.1000/s2.1",
        "verified": True,
        "provider": "semanticscholar",
        "remote_title": "S2 Fallback Paper",
    }
    cr_req, oa_req, s2_req = captured
    assert "x-api-key" not in cr_req.headers
    assert "x-api-key" not in oa_req.headers
    assert s2_req.headers.get("x-api-key") == "sk-test-s2-secret-999"
    assert s2_req.url.params.get("fields") == "title,externalIds"
    assert "mailto:" not in s2_req.headers["user-agent"]

    # Test 2: 429 retry recovery on Crossref
    attempts["cr"] = 0
    install_mock_httpx(monkeypatch, handler)
    with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
        res_retry = bibliography._verify_doi_online(client, "10.1000/retry.1", retry_backoff_seconds=0.0)
    assert res_retry["verified"] is True
    assert res_retry["provider"] == "crossref"
    assert attempts["cr"] == 2

    # Test 3: All fail -> verified False, Zero-Secret output
    install_mock_httpx(monkeypatch, handler)
    with caplog.at_level(logging.DEBUG):
        with httpx.Client(headers={"User-Agent": bibliography.USER_AGENT}) as client:
            res_fail = bibliography._verify_doi_online(client, "10.1000/fail-all", retry_backoff_seconds=0.0)
    assert res_fail == {"doi": "10.1000/fail-all", "verified": False, "provider": "none", "remote_title": ""}
    assert "sk-test-s2-secret-999" not in json.dumps(res_fail)
    assert "sk-test-s2-secret-999" not in caplog.text


def test_bibliography_end_to_end_server_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, synthetic_studies: list[dict[str, str]]
) -> None:
    _clear_all_optional_env(monkeypatch)
    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Bib Online E2E", language="en")
    coding.configure_extraction_matrix(str(proj), studies=synthetic_studies[:3], replace_existing_studies=True)

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if req.url.host == "api.crossref.org" and "2021.001" in u:
            return httpx.Response(200, json={"message": {"title": ["Study 1"]}})
        if req.url.host == "api.semanticscholar.org" and "2022.002" in u:
            return httpx.Response(200, json={"title": "Study 2"})
        return httpx.Response(404)

    captured = install_mock_httpx(monkeypatch, handler)
    raw = server.verify_and_export_bibliography(
        project_dir=str(proj),
        verify_online=True,
        mailto="researcher@example.org",
    )
    payload = json.loads(raw)
    assert payload["online_verification_ran"] is True
    assert payload["entries_exported"] == 3
    assert payload["verified_dois_count"] == 2
    assert payload["unverified_dois"] == ["10.1000/demo.2023.003"]
    assert any(r.url.params.get("mailto") == "researcher@example.org" for r in captured if r.url.host == "api.crossref.org")


# =============================================================================
# Deliverable #3: records.py (near-duplicate detection & Voyage/Cohere hook)
# =============================================================================


def test_records_unconfigured_ingest_invariant_even_with_embedding_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("VOYAGE_API_KEY", "sk-test-voyage-secret-999")
    monkeypatch.setenv("COHERE_API_KEY", "sk-test-cohere-secret-999")

    def handler(req: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Default ingest_and_deduplicate_exports must make 0 HTTP calls, saw {req.url}")

    captured = install_mock_httpx(monkeypatch, handler)

    proj = tmp_path / "slr"
    scaffold.init_research_project(str(proj), "Ingest Invariant", language="en")
    repo_root = Path(__file__).resolve().parents[1]
    scopus_csv = repo_root / "examples" / "synthetic_demo" / "sample_exports" / "scopus_sample.csv"
    openalex_csv = repo_root / "examples" / "synthetic_demo" / "sample_exports" / "openalex_sample.csv"

    res = records.ingest_and_deduplicate_exports(
        str(proj),
        [
            {"path": str(scopus_csv), "pathway": "pathway_1_primary_db", "source_db": "Scopus"},
            {"path": str(openalex_csv), "pathway": "pathway_2_secondary_db", "source_db": "OpenAlex"},
        ],
    )
    assert len(captured) == 0
    assert res["raw_records_total"] == 10
    assert res["duplicates_removed"] == 1
    assert res["unique_records_total"] == 9
    assert "near_duplicate_candidates" not in res


def test_records_lexical_near_duplicate_detection_and_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_all_optional_env(monkeypatch)

    def handler(req: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Lexical mode must make 0 HTTP calls, saw {req.url}")

    install_mock_httpx(monkeypatch, handler)

    assert records.compute_title_similarity("Parks", "Urban Parks") < 0.85
    assert records.compute_title_similarity("", "Urban Parks") == 0.0

    sample = [
        {"title": "Spatial Hedonic Pricing of Urban Pocket Parks", "year": "2021", "doi": "10.1000/a"},
        {"title": "Spatial Hedonic Pricing of Urban Pocket Park", "year": "2022", "doi": "10.1000/b"},  # typo
        {"title": "Urban Pocket Parks: Spatial Hedonic Pricing", "year": "2023", "doi": ""},  # reordered
        {"title": "Spatial Hedonic Pricing of Urban Pocket Parks", "year": "2021", "doi": "10.1000/a"},  # exact DOI dup -> skipped
        {"title": "Spatial Hedonic Pricing of Urban Pocket Parks", "year": "2021", "doi": ""},  # exact title+year dup -> skipped
        {"title": "Deep Learning for Protein Folding Dynamics", "year": "2024", "doi": "10.1000/z"},  # unrelated
    ]
    out = records.find_near_duplicate_records(sample, threshold=0.85, use_embeddings=False)
    assert out["status"] == "ok"
    assert out["method"] == "lexical"
    assert out["provider"] == "none"
    assert out["pairs_count"] >= 2
    pair_indices = {(p["index_a"], p["index_b"]) for p in out["pairs"]}
    assert (0, 1) in pair_indices
    assert (0, 2) in pair_indices
    assert (0, 3) not in pair_indices
    assert (0, 4) not in pair_indices
    assert all(5 not in (p["index_a"], p["index_b"]) for p in out["pairs"])


def test_records_voyage_cohere_embeddings_and_fail_safe_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _clear_all_optional_env(monkeypatch)
    monkeypatch.setenv("VOYAGE_API_KEY", "sk-test-voyage-secret-999")
    monkeypatch.setenv("COHERE_API_KEY", "sk-test-cohere-secret-999")

    sample = [
        {"title": "Urban Green Space Valuation Methods", "year": "2022", "doi": "10.1000/1"},
        {"title": "Monetary Appraisal of City Parks", "year": "2023", "doi": "10.1000/2"},
        {"title": "Quantum Cryptography Protocols", "year": "2024", "doi": "10.1000/3"},
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "api.voyageai.com":
            body = json.loads(req.content.decode("utf-8"))
            assert body["model"] == "voyage-3-lite"
            assert req.headers.get("authorization") == "Bearer sk-test-voyage-secret-999"
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"index": 2, "embedding": [0.0, 1.0]},
                        {"index": 0, "embedding": [1.0, 0.0]},
                        {"index": 1, "embedding": [0.98, 0.198]},
                    ]
                },
            )
        if req.url.host == "api.cohere.com":
            body = json.loads(req.content.decode("utf-8"))
            assert body["model"] == "embed-english-v3.0"
            assert req.headers.get("authorization") == "Bearer sk-test-cohere-secret-999"
            return httpx.Response(
                200,
                json={"embeddings": {"float": [[1.0, 0.0], [0.99, 0.14], [0.0, 1.0]]}},
            )
        raise AssertionError(f"Unexpected host {req.url.host}")

    install_mock_httpx(monkeypatch, handler)
    voy = records.find_near_duplicate_records(sample, threshold=0.90, use_embeddings=True, provider="voyage")
    assert voy["method"] == "voyage"
    assert voy["provider"] == "voyage"
    assert voy["pairs_count"] == 1
    assert voy["pairs"][0]["index_a"] == 0
    assert voy["pairs"][0]["index_b"] == 1

    coh = records.find_near_duplicate_records(sample, threshold=0.90, use_embeddings=True, provider="cohere")
    assert coh["method"] == "cohere"
    assert coh["provider"] == "cohere"
    assert coh["pairs_count"] == 1

    # Fail-safe HTTP 500 fallback + Zero-Secret
    def err_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "upstream crash"})

    install_mock_httpx(monkeypatch, err_handler)
    with caplog.at_level(logging.DEBUG):
        fb = records.find_near_duplicate_records(
            [
                {"title": "Spatial Hedonic Pricing of Urban Pocket Parks", "year": "2021", "doi": "10.1000/a"},
                {"title": "Spatial Hedonic Pricing of Urban Pocket Park", "year": "2022", "doi": "10.1000/b"},
            ],
            threshold=0.85,
            use_embeddings=True,
        )
    assert fb["method"] == "lexical_fallback"
    assert fb["provider"] == "none"
    assert fb["fallback_reason"] == "http_500"
    assert fb["pairs_count"] == 1
    serialized = json.dumps(fb)
    for secret in SENTINEL_SECRETS:
        assert secret not in serialized
        assert secret not in caplog.text

    # Opt-in detect_near_duplicates=True on ingest_and_deduplicate_exports
    proj = tmp_path / "slr_optin"
    scaffold.init_research_project(str(proj), "Near Dup OptIn", language="en")
    csv_path = tmp_path / "near_dup.csv"
    csv_path.write_text(
        "Authors,Year,Title,Source title,DOI\n"
        '"Alvarez, M.",2021,Spatial Hedonic Pricing of Urban Pocket Parks,J Urban Val,10.1000/nd1\n'
        '"Alvarez, M.",2022,Spatial Hedonic Pricing of Urban Pocket Park,J Urban Val,10.1000/nd2\n',
        encoding="utf-8",
    )
    ing_opt = records.ingest_and_deduplicate_exports(
        str(proj),
        [{"path": str(csv_path), "pathway": "pathway_1_primary_db", "source_db": "Scopus"}],
        detect_near_duplicates=True,
        near_dup_threshold=0.85,
        use_embeddings=False,
    )
    assert ing_opt["unique_records_total"] == 2
    assert ing_opt["near_duplicate_method"] == "lexical"
    assert len(ing_opt["near_duplicate_candidates"]) == 1


def test_mcp_tool_count_at_16() -> None:
    import asyncio

    tools = asyncio.run(server.mcp.list_tools())
    assert len(tools) == 16


def test_b04_b05_b06_ris_eof_single_space_bib_dedup_and_tabstack_markdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # B-04: RIS EOF without ER  - and single-space tags
    ris_file = tmp_path / "mixed.ris"
    ris_file.write_text(
        "TY - JOUR\n"
        "AU - Doe, Jane\n"
        "TI - First Single Space Study\n"
        "PY - 2024\n"
        "ER -\n"
        "TY  - JOUR\n"
        "AU  - Roe, John\n"
        "TI  - Trailing EOF Study Without ER\n"
        "PY  - 2025\n",
        encoding="utf-8",
    )
    parsed_ris = records.parse_ris_export(ris_file)
    assert len(parsed_ris) == 2
    assert parsed_ris[0]["title"] == "First Single Space Study"
    assert parsed_ris[1]["title"] == "Trailing EOF Study Without ER"

    # B-05: Duplicate BibTeX citekey disambiguation
    proj = tmp_path / "slr_bib_dedup"
    scaffold.init_research_project(str(proj), "Bib Dedup", language="en")
    extras = [
        {"study_code": "S01", "citekey": "smith2024_s01", "authors": "Smith, A.", "year": "2024", "title": "Paper One", "venue": "J1"},
        {"study_code": "S02", "citekey": "smith2024_s01", "authors": "Smith, A.", "year": "2024", "title": "Paper Two", "venue": "J2"},
        {"study_code": "S03", "citekey": "smith2024_s01", "authors": "Smith, A.", "year": "2024", "title": "Paper Three", "venue": "J3"},
    ]
    bib_res = bibliography.verify_and_export_bibliography(str(proj), extra_references=extras, verify_online=False)
    bib_text = Path(bib_res["bib_path"]).read_text(encoding="utf-8")
    import re as _re

    keys = _re.findall(r"@article\{([^,]+),", bib_text)
    assert len(keys) == 3
    assert len(set(keys)) == 3

    # B-06: _resolve_pdf_via_tabstack reads markdown and nested data.markdown
    _clear_all_optional_env(monkeypatch)
    for payload in (
        {"markdown": "[Download PDF](https://example.org/direct-md.pdf)"},
        {"data": {"markdown": "[Download PDF](https://example.org/nested-md.pdf)"}},
    ):
        with httpx.Client(
            transport=httpx.MockTransport(lambda _r, p=payload: httpx.Response(200, json=p))
        ) as client:
            pdf_url, blocked, err = acquisition._resolve_pdf_via_tabstack(
                client,
                "https://example.org/abs/1",
                "sk-test-tabstack-secret-999",
                "https://api.tabstack.ai/v1/extract/markdown",
            )
        assert blocked is False
        assert err is None
        assert pdf_url is not None and pdf_url.endswith(".pdf")
