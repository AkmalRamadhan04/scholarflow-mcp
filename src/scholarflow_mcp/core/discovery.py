"""Stage 0b / 1a+: Federated scholarly literature discovery (OpenAlex, Crossref, Semantic Scholar, & SciSpace v1)
with deterministic DOI/title deduplication, Zero-Secret header isolation, and direct SPAR-4-SLR CSV export.
"""

from __future__ import annotations

import csv
import os
import re
from pathlib import Path
from typing import Any

import httpx

from scholarflow_mcp.core.records import compute_title_similarity, normalize_doi, normalize_title

USER_AGENT = "ScholarFlowMCP/0.2.0 (https://github.com/AkmalRamadhan04/scholarflow-mcp; academic-slr)"


def _clean_secret(val: str | None) -> str:
    return (val or "").replace("\r", "").replace("\n", "").strip()


def _slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:40] or "query"


def _reconstruct_openalex_abstract(inv_idx: dict[str, list[int]] | None) -> str:
    if not isinstance(inv_idx, dict) or not inv_idx:
        return ""
    pos_map: dict[int, str] = {}
    for word, positions in inv_idx.items():
        if isinstance(positions, list):
            for p in positions:
                if isinstance(p, int) and 0 <= p < 2000:
                    pos_map[p] = str(word)
    if not pos_map:
        return ""
    return " ".join(pos_map[k] for k in sorted(pos_map))


def _query_openalex(
    client: httpx.Client,
    query: str,
    limit: int,
    year_from: int | None,
    mailto: str,
) -> list[dict[str, Any]]:
    params: dict[str, str] = {
        "search": query,
        "per-page": str(max(1, min(limit, 50))),
    }
    if year_from is not None:
        params["filter"] = f"from_publication_date:{int(year_from)}-01-01"
    if mailto:
        params["mailto"] = mailto
    ua = f"{USER_AGENT[:-1]}; mailto:{mailto})" if mailto else USER_AGENT
    resp = client.get("https://api.openalex.org/works", params=params, headers={"User-Agent": ua})
    if resp.status_code != 200:
        return []
    out: list[dict[str, Any]] = []
    for item in resp.json().get("results") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("display_name") or "").strip()
        if not title:
            continue
        auths: list[str] = []
        for au in item.get("authorships") or []:
            if isinstance(au, dict):
                nm = str((au.get("author") or {}).get("display_name") or "").strip()
                if nm:
                    auths.append(nm)
        loc = item.get("primary_location") or {}
        src = (loc.get("source") or {}) if isinstance(loc, dict) else {}
        venue = str(src.get("display_name") or "").strip()
        oa = item.get("open_access") or {}
        oa_url = str((oa.get("oa_url") if isinstance(oa, dict) else "") or "").strip()
        doi = normalize_doi(str(item.get("doi") or ""))
        out.append(
            {
                "title": title,
                "authors": "; ".join(auths) or "Anonymous",
                "year": str(item.get("publication_year") or ""),
                "venue": venue,
                "doi": doi,
                "url": oa_url or (f"https://doi.org/{doi}" if doi else str(item.get("id") or "")),
                "open_access_url": oa_url,
                "citation_count": int(item.get("cited_by_count") or 0),
                "abstract": _reconstruct_openalex_abstract(item.get("abstract_inverted_index")),
                "tldr": "",
                "source_db": "OpenAlex",
            }
        )
    return out


def _query_crossref(
    client: httpx.Client,
    query: str,
    limit: int,
    year_from: int | None,
    mailto: str,
) -> list[dict[str, Any]]:
    params: dict[str, str] = {
        "query.bibliographic": query,
        "rows": str(max(1, min(limit, 50))),
    }
    if year_from is not None:
        params["filter"] = f"from-pub-date:{int(year_from)}-01-01"
    if mailto:
        params["mailto"] = mailto
    ua = f"{USER_AGENT[:-1]}; mailto:{mailto})" if mailto else USER_AGENT
    resp = client.get("https://api.crossref.org/works", params=params, headers={"User-Agent": ua})
    if resp.status_code != 200:
        return []
    out: list[dict[str, Any]] = []
    msg = resp.json().get("message") or {}
    for item in msg.get("items") or []:
        if not isinstance(item, dict):
            continue
        titles = item.get("title") or []
        title = str(titles[0] if titles else "").strip()
        if not title:
            continue
        auths: list[str] = []
        for au in item.get("author") or []:
            if isinstance(au, dict):
                fam = str(au.get("family") or "").strip()
                giv = str(au.get("given") or "").strip()
                nm = f"{fam}, {giv}".strip(", ") if fam else giv
                if nm:
                    auths.append(nm)
        containers = item.get("container-title") or []
        venue = str(containers[0] if containers else "").strip()
        yr = ""
        for date_key in ("published-print", "published-online", "issued", "created"):
            parts = ((item.get(date_key) or {}).get("date-parts") or [[]])[0]
            if parts and parts[0]:
                yr = str(parts[0])
                break
        doi = normalize_doi(str(item.get("DOI") or ""))
        raw_abs = re.sub(r"<[^>]+>", " ", str(item.get("abstract") or "")).strip()
        out.append(
            {
                "title": title,
                "authors": "; ".join(auths) or "Anonymous",
                "year": yr,
                "venue": venue,
                "doi": doi,
                "url": f"https://doi.org/{doi}" if doi else str(item.get("URL") or ""),
                "open_access_url": "",
                "citation_count": int(item.get("is-referenced-by-count") or 0),
                "abstract": re.sub(r"\s+", " ", raw_abs),
                "tldr": "",
                "source_db": "Crossref",
            }
        )
    return out


def _query_scispace(
    client: httpx.Client,
    query: str,
    limit: int,
    year_from: int | None,
    api_key: str,
    base_url: str,
    api_version: str,
) -> list[dict[str, Any]]:
    headers = {
        "api-key": api_key,
        "scispace-version": api_version,
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }
    resp = client.post(
        f"{base_url.rstrip('/')}/search",
        headers=headers,
        json={"query": query},
    )
    if resp.status_code != 200:
        return []
    payload = resp.json()
    rows = payload.get("data") if isinstance(payload, dict) else []
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for item in rows[: max(1, limit * 2)]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        yr_val = item.get("year")
        if year_from is not None and isinstance(yr_val, int) and yr_val < year_from:
            continue
        raw_authors = item.get("authors")
        auth_rows = raw_authors.get("data") if isinstance(raw_authors, dict) else raw_authors
        auths: list[str] = []
        if isinstance(auth_rows, list):
            for au in auth_rows:
                if isinstance(au, dict) and au.get("name"):
                    auths.append(str(au["name"]).strip())
                elif isinstance(au, str) and au.strip():
                    auths.append(au.strip())
        jrn = item.get("journal") or item.get("conference")
        venue = str(jrn.get("name") or "").strip() if isinstance(jrn, dict) else str(jrn or "").strip()
        doi = normalize_doi(str(item.get("doi") or ""))
        oa_url = str(item.get("open_access_url") or item.get("fulltext_url") or "").strip()
        out.append(
            {
                "title": title,
                "authors": "; ".join(auths) or "Anonymous",
                "year": str(yr_val or ""),
                "venue": venue,
                "doi": doi,
                "url": oa_url or (f"https://doi.org/{doi}" if doi else ""),
                "open_access_url": oa_url,
                "citation_count": int(item.get("citation_count") or 0),
                "abstract": str(item.get("abstract") or "").strip(),
                "tldr": str(item.get("tldr") or "").strip(),
                "source_db": "SciSpace",
            }
        )
        if len(out) >= limit:
            break
    return out


def _query_semantic_scholar(
    client: httpx.Client,
    query: str,
    limit: int,
    year_from: int | None,
    api_key: str,
) -> list[dict[str, Any]]:
    headers = {"User-Agent": USER_AGENT}
    if api_key:
        headers["x-api-key"] = api_key
    params: dict[str, str] = {
        "query": query,
        "limit": str(max(1, min(limit, 50))),
        "fields": "title,authors,year,venue,externalIds,citationCount,openAccessPdf,abstract,tldr",
    }
    if year_from is not None:
        params["year"] = f"{int(year_from)}-"
    resp = client.get(
        "https://api.semanticscholar.org/graph/v1/paper/search",
        params=params,
        headers=headers,
    )
    if resp.status_code != 200:
        return []
    out: list[dict[str, Any]] = []
    for item in resp.json().get("data") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        auths = [
            str(a.get("name") or "").strip()
            for a in (item.get("authors") or [])
            if isinstance(a, dict) and a.get("name")
        ]
        ext = item.get("externalIds") or {}
        doi = normalize_doi(str(ext.get("DOI") or "")) if isinstance(ext, dict) else ""
        oa_pdf = item.get("openAccessPdf") or {}
        oa_url = str(oa_pdf.get("url") or "").strip() if isinstance(oa_pdf, dict) else ""
        tldr_obj = item.get("tldr") or {}
        tldr = str(tldr_obj.get("text") or "").strip() if isinstance(tldr_obj, dict) else ""
        out.append(
            {
                "title": title,
                "authors": "; ".join(auths) or "Anonymous",
                "year": str(item.get("year") or ""),
                "venue": str(item.get("venue") or "").strip(),
                "doi": doi,
                "url": oa_url or (f"https://doi.org/{doi}" if doi else ""),
                "open_access_url": oa_url,
                "citation_count": int(item.get("citationCount") or 0),
                "abstract": str(item.get("abstract") or "").strip(),
                "tldr": tldr,
                "source_db": "SemanticScholar",
            }
        )
    return out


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
) -> dict[str, Any]:
    """Federated scholarly discovery across OpenAlex, Crossref, SciSpace v1, & Semantic Scholar with deterministic dedup."""
    q = str(query or "").strip()
    if not q:
        raise ValueError("Search query must be non-empty.")

    mailto = _clean_secret(os.environ.get("SCHOLARFLOW_MAILTO") or os.environ.get("OPENALEX_MAILTO"))
    sc_key = _clean_secret(os.environ.get("SCISPACE_API_KEY"))
    sc_base = _clean_secret(os.environ.get("SCISPACE_BASE_URL")) or "https://api.scispace.com/v1"
    sc_ver = _clean_secret(os.environ.get("SCISPACE_VERSION")) or "2026-10-19"
    s2_key = _clean_secret(os.environ.get("SEMANTIC_SCHOLAR_API_KEY"))

    enable_scispace = bool(sc_key) if use_scispace is None else (bool(use_scispace) and bool(sc_key))
    enable_s2 = bool(s2_key) if use_semantic_scholar is None else bool(use_semantic_scholar)

    raw_records: list[dict[str, Any]] = []
    sources_queried: list[str] = []
    per_source_counts: dict[str, int] = {}

    with httpx.Client(timeout=timeout_seconds) as client:
        if use_openalex:
            sources_queried.append("OpenAlex")
            try:
                rows = _query_openalex(client, q, limit_per_source, year_from, mailto)
            except Exception:
                rows = []
            per_source_counts["OpenAlex"] = len(rows)
            raw_records.extend(rows)

        if use_crossref:
            sources_queried.append("Crossref")
            try:
                rows = _query_crossref(client, q, limit_per_source, year_from, mailto)
            except Exception:
                rows = []
            per_source_counts["Crossref"] = len(rows)
            raw_records.extend(rows)

        if enable_scispace:
            sources_queried.append("SciSpace")
            try:
                rows = _query_scispace(client, q, limit_per_source, year_from, sc_key, sc_base, sc_ver)
            except Exception:
                rows = []
            per_source_counts["SciSpace"] = len(rows)
            raw_records.extend(rows)

        if enable_s2:
            sources_queried.append("SemanticScholar")
            try:
                rows = _query_semantic_scholar(client, q, limit_per_source, year_from, s2_key)
            except Exception:
                rows = []
            per_source_counts["SemanticScholar"] = len(rows)
            raw_records.extend(rows)

    deduped: list[dict[str, Any]] = []
    by_doi: dict[str, dict[str, Any]] = {}

    for rec in raw_records:
        doi = rec["doi"]
        matched: dict[str, Any] | None = None
        if doi and doi in by_doi:
            matched = by_doi[doi]
        else:
            norm_t = normalize_title(rec["title"])
            if norm_t:
                for existing in deduped:
                    if doi and existing["doi"]:
                        continue  # two different DOIs are two different works
                    if compute_title_similarity(rec["title"], existing["title"]) >= 0.92:
                        matched = existing
                        break

        if matched is not None:
            if rec["source_db"] not in matched["sources_matched"]:
                matched["sources_matched"].append(rec["source_db"])
            for field in ("doi", "venue", "year", "open_access_url", "abstract", "tldr", "url"):
                if not matched.get(field) and rec.get(field):
                    matched[field] = rec[field]
            if matched.get("authors") == "Anonymous" and rec.get("authors") != "Anonymous":
                matched["authors"] = rec["authors"]
            matched["citation_count"] = max(int(matched.get("citation_count") or 0), int(rec.get("citation_count") or 0))
            if matched["doi"] and matched["doi"] not in by_doi:
                by_doi[matched["doi"]] = matched
        else:
            entry = {
                **rec,
                "sources_matched": [rec["source_db"]],
            }
            deduped.append(entry)
            if doi:
                by_doi[doi] = entry

    csv_written: str | None = None
    target_csv: Path | None = None
    if export_csv_path:
        target_csv = Path(export_csv_path).resolve()
    elif project_dir:
        target_csv = Path(project_dir).resolve() / "01_Search_Logs" / "exports" / f"federated_{_slugify(q)}.csv"

    if target_csv is not None:
        target_csv.parent.mkdir(parents=True, exist_ok=True)
        with target_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=["Title", "Authors", "Year", "Venue", "DOI", "URL", "Abstract", "Source_DB"],
            )
            writer.writeheader()
            for r in deduped:
                writer.writerow(
                    {
                        "Title": r["title"],
                        "Authors": r["authors"],
                        "Year": r["year"],
                        "Venue": r["venue"],
                        "DOI": r["doi"],
                        "URL": r["url"],
                        "Abstract": r["abstract"] or r["tldr"],
                        "Source_DB": "+".join(r["sources_matched"]),
                    }
                )
        csv_written = str(target_csv)

    return {
        "status": "ok",
        "query": q,
        "sources_queried": sources_queried,
        "per_source_counts": per_source_counts,
        "raw_total": len(raw_records),
        "unique_count": len(deduped),
        "duplicates_removed": len(raw_records) - len(deduped),
        "exported_csv_path": csv_written,
        "results": deduped,
    }
