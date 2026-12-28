"""Stage 1: Multi-database bibliographic ingestion, deduplication & SPAR-4-SLR / PRISMA reconciliation."""

from __future__ import annotations

import csv
import difflib
import math
import os
import re
import unicodedata
from pathlib import Path
from typing import Any

import httpx
import openpyxl

from scholarflow_mcp.config import ProjectConfig
from scholarflow_mcp.core.excel_utils import style_sheet

PATHWAY_KEYS = (
    "pathway_1_primary_db",
    "pathway_2_secondary_db",
    "pathway_3_web_complement",
    "pathway_4_team_seed",
    "pathway_5_snowballing",
)


def normalize_doi(raw: str | None) -> str:
    if not raw:
        return ""
    s = str(raw).strip().lower()
    s = re.sub(r"^https?://(dx\.)?doi\.org/", "", s)
    s = re.sub(r"^doi:\s*", "", s)
    return s.strip().rstrip(".")


def normalize_title(raw: str | None) -> str:
    if not raw:
        return ""
    # Accents are dropped ("qualité" = "qualite"), but letters of every script are kept: without them, two
    # different Chinese or Arabic titles that share "COVID-19" would look the same.
    s = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFKD", str(raw)))
    s = unicodedata.normalize("NFKC", s).casefold()
    s = "".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in s)
    return " ".join(s.split())


def compute_title_similarity(title_a: str | None, title_b: str | None) -> float:
    """Compute deterministic lexical similarity in [0.0, 1.0] between two paper titles."""
    na = normalize_title(title_a)
    nb = normalize_title(title_b)
    if not na or not nb:
        return 0.0
    seq_ratio = difflib.SequenceMatcher(None, na, nb).ratio()
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    if len(tokens_a) < 2 or len(tokens_b) < 2:
        return round(seq_ratio, 4)
    union = tokens_a | tokens_b
    jaccard = len(tokens_a & tokens_b) / len(union) if union else 0.0
    return round(max(seq_ratio, jaccard), 4)


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a <= 0.0 or norm_b <= 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class _EmbeddingHTTPStatusError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"http_{status_code}")
        self.status_code = status_code


def _clean_api_key(raw: str | None) -> str:
    return (raw or "").replace("\r", "").replace("\n", "").strip()


def _fetch_embeddings(
    texts: list[str],
    provider: str,
    api_key: str,
    timeout_seconds: float = 10.0,
) -> list[list[float]]:
    key = _clean_api_key(api_key)
    if not key:
        raise ValueError("MissingEmbeddingAPIKey")

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout_seconds) as client:
        if provider == "voyage":
            resp = client.post(
                "https://api.voyageai.com/v1/embeddings",
                headers=headers,
                json={"input": texts, "model": "voyage-3-lite"},
            )
            if resp.status_code != 200:
                raise _EmbeddingHTTPStatusError(resp.status_code)
            payload = resp.json()
            data = payload.get("data")
            if not isinstance(data, list) or len(data) != len(texts):
                raise ValueError("MalformedVoyageResponse")
            ordered = sorted(
                enumerate(data),
                key=lambda item: int(item[1].get("index", item[0])) if isinstance(item[1], dict) else item[0],
            )
            vectors = [[float(x) for x in item[1]["embedding"]] for item in ordered]
            return vectors

        if provider == "cohere":
            resp = client.post(
                "https://api.cohere.com/v2/embed",
                headers=headers,
                json={
                    "texts": texts,
                    "model": "embed-english-v3.0",
                    "input_type": "clustering",
                    "embedding_types": ["float"],
                },
            )
            if resp.status_code != 200:
                raise _EmbeddingHTTPStatusError(resp.status_code)
            payload = resp.json()
            emb = payload.get("embeddings")
            raw_vecs = emb.get("float") if isinstance(emb, dict) else emb
            if not isinstance(raw_vecs, list) or len(raw_vecs) != len(texts):
                raise ValueError("MalformedCohereResponse")
            return [[float(x) for x in vec] for vec in raw_vecs]

    raise ValueError("UnsupportedEmbeddingProvider")


def find_near_duplicate_records(
    records: list[dict[str, Any]],
    *,
    threshold: float = 0.85,
    use_embeddings: bool = False,
    provider: str | None = None,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Identify advisory near-duplicate record pairs without modifying records.

    Uses deterministic lexical similarity by default (`use_embeddings=False`, zero HTTP/env reads).
    When `use_embeddings=True`, uses opt-in `VOYAGE_API_KEY` or `COHERE_API_KEY` with fail-safe
    fallback to deterministic lexical similarity.
    """
    method = "lexical"
    used_provider = "none"
    fallback_reason: str | None = None
    embeddings: list[list[float]] | None = None

    if use_embeddings:
        voyage_key = _clean_api_key(os.environ.get("VOYAGE_API_KEY"))
        cohere_key = _clean_api_key(os.environ.get("COHERE_API_KEY"))
        chosen_provider = "none"
        chosen_key = ""

        if provider is None:
            if voyage_key:
                chosen_provider, chosen_key = "voyage", voyage_key
            elif cohere_key:
                chosen_provider, chosen_key = "cohere", cohere_key
        else:
            prov_norm = provider.strip().lower()
            if prov_norm == "voyage":
                chosen_provider, chosen_key = "voyage", voyage_key
            elif prov_norm == "cohere":
                chosen_provider, chosen_key = "cohere", cohere_key

        if not chosen_key or chosen_provider == "none":
            method = "lexical_fallback"
            used_provider = "none"
            fallback_reason = "missing_api_key"
        elif len(records) < 2:
            method = chosen_provider
            used_provider = chosen_provider
        else:
            texts = [str(r.get("title") or "").strip() or "untitled" for r in records]
            try:
                embeddings = _fetch_embeddings(
                    texts,
                    chosen_provider,
                    chosen_key,
                    timeout_seconds=timeout_seconds,
                )
                method = chosen_provider
                used_provider = chosen_provider
            except _EmbeddingHTTPStatusError as exc:
                method = "lexical_fallback"
                used_provider = "none"
                fallback_reason = f"http_{exc.status_code}"
                embeddings = None
            except Exception as exc:
                method = "lexical_fallback"
                used_provider = "none"
                fallback_reason = type(exc).__name__
                embeddings = None

    pairs: list[dict[str, Any]] = []
    n = len(records)
    for i in range(n):
        rec_a = records[i]
        doi_a = normalize_doi(rec_a.get("doi"))
        title_a = str(rec_a.get("title") or "")
        norm_a = normalize_title(title_a)
        year_a = str(rec_a.get("year") or "")[:4]
        for j in range(i + 1, n):
            rec_b = records[j]
            doi_b = normalize_doi(rec_b.get("doi"))
            if doi_a and doi_a == doi_b:
                continue
            title_b = str(rec_b.get("title") or "")
            norm_b = normalize_title(title_b)
            year_b = str(rec_b.get("year") or "")[:4]
            if norm_a and norm_a == norm_b and year_a == year_b and not (doi_a and doi_b):
                continue

            if embeddings is not None:
                sim = round(_cosine_similarity(embeddings[i], embeddings[j]), 4)
            else:
                sim = compute_title_similarity(title_a, title_b)

            if sim >= threshold:
                pairs.append(
                    {
                        "index_a": i,
                        "index_b": j,
                        "title_a": title_a,
                        "title_b": title_b,
                        "year_a": year_a,
                        "year_b": year_b,
                        "doi_a": doi_a,
                        "doi_b": doi_b,
                        "similarity": sim,
                    }
                )

    pairs.sort(key=lambda p: (-float(p["similarity"]), int(p["index_a"]), int(p["index_b"])))
    out: dict[str, Any] = {
        "status": "ok",
        "method": method,
        "provider": used_provider,
        "threshold": threshold,
        "pairs_count": len(pairs),
        "pairs": pairs,
    }
    if fallback_reason is not None:
        out["fallback_reason"] = fallback_reason
    return out


def _pick(row: dict[str, Any], candidates: tuple[str, ...]) -> str:
    lower_map = {k.strip().lower().lstrip("\ufeff"): v for k, v in row.items() if k}
    for key in candidates:
        if key in lower_map and lower_map[key] not in (None, ""):
            return str(lower_map[key]).strip()
    return ""


def parse_csv_export(path: Path) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            title = _pick(row, ("title", "document title", "article title", "ti", "judul"))
            if not title:
                continue
            authors = _pick(row, ("authors", "author", "author(s)", "au", "penulis", "creator"))
            year = _pick(row, ("year", "publication year", "py", "tahun", "date"))[:4]
            venue = _pick(
                row,
                ("source title", "source", "journal", "venue", "publication title", "jo", "t2"),
            )
            doi = normalize_doi(_pick(row, ("doi", "di", "do")))
            url = _pick(row, ("link", "url", "articleurl", "ur", "citesurl"))
            records.append(
                {
                    "authors": authors,
                    "year": year,
                    "title": title,
                    "venue": venue,
                    "doi": doi,
                    "url": url,
                }
            )
    return records


def parse_ris_export(path: Path) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    current: dict[str, Any] = {"authors": []}

    def _flush() -> None:
        if current.get("title"):
            records.append(
                {
                    "authors": "; ".join(current.get("authors", [])),
                    "year": str(current.get("year", ""))[:4],
                    "title": str(current.get("title", "")),
                    "venue": str(current.get("venue", "")),
                    "doi": normalize_doi(current.get("doi", "")),
                    "url": str(current.get("url", "")),
                }
            )

    for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if re.match(r"^ER\s+-\s*$", line):
            _flush()
            current = {"authors": []}
            continue
        m = re.match(r"^([A-Z0-9]{2})\s+-\s*(.*)$", line)
        if not m:
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag in ("AU", "A1"):
            current.setdefault("authors", []).append(val)
        elif tag in ("TI", "T1") and not current.get("title"):
            current["title"] = val
        elif tag in ("PY", "Y1") and not current.get("year"):
            current["year"] = val[:4]
        elif tag in ("JO", "T2", "JF") and not current.get("venue"):
            current["venue"] = val
        elif tag == "DO" and not current.get("doi"):
            current["doi"] = val
        elif tag == "UR" and not current.get("url"):
            current["url"] = val
    _flush()
    return records


def parse_bib_export(path: Path) -> list[dict[str, str]]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    entries = re.split(r"(?m)^@\w+\s*\{", text)[1:]
    records: list[dict[str, str]] = []
    for entry in entries:
        fields: dict[str, str] = {}
        for m in re.finditer(r"(\w+)\s*=\s*(?:\{((?:[^{}]|\{[^{}]*\})*)\}|\"([^\"]*)\"|(\d+))", entry):
            key = m.group(1).lower()
            val = (m.group(2) or m.group(3) or m.group(4) or "").strip()
            fields[key] = re.sub(r"\s+", " ", val)
        if not fields.get("title"):
            continue
        records.append(
            {
                "authors": fields.get("author", ""),
                "year": fields.get("year", "")[:4],
                "title": fields.get("title", ""),
                "venue": fields.get("journal", fields.get("booktitle", "")),
                "doi": normalize_doi(fields.get("doi", "")),
                "url": fields.get("url", ""),
            }
        )
    return records


def _first_family_name(authors: Any) -> str:
    """Family name of the first author: "li" for "Li, W.; Chen, L.", "Li W., Chen L." and "Wei Li"."""
    first = re.split(r"[;,]|\band\b|&", str(authors or ""))[0]
    names = [n for n in normalize_title(first).split() if len(n) > 1]
    return names[-1] if names else ""


def ingest_and_deduplicate_exports(
    project_dir: str,
    export_files: list[dict[str, str]],
    reset_existing: bool = True,
    *,
    detect_near_duplicates: bool = False,
    near_dup_threshold: float = 0.85,
    use_embeddings: bool = False,
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    """Ingest CSV/RIS/BibTeX exports across 5 SPAR-4-SLR pathways, deduplicate, and update Search_Log.xlsx.

    With `reset_existing=False` the import is added to the logged candidates: records already in the log
    are skipped as duplicates and the pathway counts grow by the new unique records.

    Records that share a title but are counted separately (e.g., a preprint and its journal version) are
    always listed in `same_title_records`.

    Each item in `export_files` should be:
        {"path": "...", "pathway": "pathway_1_primary_db", "source_db": "Scopus"}
    """
    root = Path(project_dir).resolve()
    cfg = ProjectConfig.load(root)
    preset = cfg.preset()
    log_path = cfg.resolve_path(root, "search_log_file")

    wb = openpyxl.load_workbook(log_path)
    ws_cand = wb[preset.sheet_candidates]
    if reset_existing and ws_cand.max_row > 1:
        ws_cand.delete_rows(2, ws_cand.max_row - 1)

    seen_dois: set[str] = set()
    title_dois: dict[tuple[str, str], set[str]] = {}
    # Kept records without a DOI: authors, and the log row or the record of this import. A duplicate with the
    # same first author may bring the DOI.
    without_doi: dict[tuple[str, str], tuple[Any, int | dict[str, str]]] = {}

    def _title_key(title: Any, year: Any) -> tuple[str, str]:
        return normalize_title(title), str(year or "")[:4]

    def _is_duplicate(title: Any, year: Any, doi: str) -> bool:
        """Check a record against everything seen so far, then remember it."""
        tkey = _title_key(title, year)
        known_dois = title_dois.get(tkey)
        # Same title and year means duplicate, unless both sides carry a DOI and the DOIs differ
        is_dup = bool(doi and doi in seen_dois) or (known_dois is not None and not (doi and known_dois))
        if known_dois is None and tkey[0] and not is_dup:
            known_dois = title_dois[tkey] = set()
        if doi:
            seen_dois.add(doi)
            if known_dois is not None:
                known_dois.add(doi)
        return is_dup

    logged_rows: dict[str, int] = {k: 0 for k in PATHWAY_KEYS}
    col = {c.value: i for i, c in enumerate(ws_cand[1])}
    for row_no, row in enumerate(ws_cand.iter_rows(min_row=2, values_only=True), start=2):
        title, year, doi, authors = (
            row[col.get(h, pos)] for h, pos in (("Title", 5), ("Year", 4), ("DOI", 7), ("Authors", 3))
        )
        if not title:
            continue
        if not _is_duplicate(title, year, normalize_doi(doi)) and not normalize_doi(doi):
            without_doi[_title_key(title, year)] = (authors, row_no)
        logged_pathway = row[col.get("Pathway", 1)]
        if logged_pathway in logged_rows:
            logged_rows[logged_pathway] += 1

    pathway_raw: dict[str, int] = {k: 0 for k in PATHWAY_KEYS}
    pathway_unique: dict[str, int] = {k: 0 for k in PATHWAY_KEYS}
    unique_records: list[dict[str, str]] = []
    duplicates_removed = 0

    for spec in export_files:
        if not spec.get("path"):
            raise ValueError("Every item in `export_files` needs a `path`.")
        fp = Path(spec["path"])
        if not fp.is_absolute():
            fp = root / fp
        if not fp.exists():
            raise FileNotFoundError(f"Export file not found: {fp}")
        pathway = spec.get("pathway", "pathway_1_primary_db")
        if pathway not in PATHWAY_KEYS:
            raise ValueError(f"Invalid pathway '{pathway}'. Must be one of {PATHWAY_KEYS}.")
        source_db = spec.get("source_db", fp.stem)

        ext = fp.suffix.lower()
        if ext == ".csv":
            rows = parse_csv_export(fp)
        elif ext == ".ris":
            rows = parse_ris_export(fp)
        elif ext == ".bib":
            rows = parse_bib_export(fp)
        else:
            raise ValueError(f"Unsupported export extension '{ext}' for {fp.name}. Use .csv, .ris, or .bib.")

        pathway_raw[pathway] += len(rows)
        for rec in rows:
            doi = normalize_doi(rec.get("doi"))
            tkey = _title_key(rec.get("title"), rec.get("year"))
            is_new_doi = bool(doi) and doi not in seen_dois
            if _is_duplicate(rec.get("title"), rec.get("year"), doi):
                duplicates_removed += 1
                authors, kept = without_doi.get(tkey, (None, None))
                family_names = {_first_family_name(authors), _first_family_name(rec.get("authors"))} - {""}
                if kept is not None and is_new_doi and len(family_names) < 2:
                    del without_doi[tkey]
                    if isinstance(kept, int):
                        ws_cand.cell(kept, col.get("DOI", 7) + 1).value = doi
                    else:
                        kept["doi"] = doi
                continue
            pathway_unique[pathway] += 1
            unique_records.append(
                {
                    "pathway": pathway,
                    "source_db": source_db,
                    **rec,
                    "doi": doi,
                }
            )
            if not doi:
                without_doi[tkey] = (rec.get("authors"), unique_records[-1])

    # Continue after the highest logged ID: rows may have been deleted by hand since the last import
    logged_ids = (re.fullmatch(r"R(\d+)", str(c.value or "").strip()) for c in ws_cand["A"][1:])
    last_id = max([ws_cand.max_row - 1, *(int(m.group(1)) for m in logged_ids if m)])
    for offset, rec in enumerate(unique_records, start=1):
        rec_id = f"R{last_id + offset:04d}"
        ws_cand.append(
            [
                rec_id,
                rec["pathway"],
                rec["source_db"],
                rec["authors"],
                rec["year"],
                rec["title"],
                rec["venue"],
                rec["doi"],
                rec["url"],
                "Pending",
                "Not_Retrieved",
                "Pending",
                "",
                "",
            ]
        )
    style_sheet(ws_cand)

    # Same title, counted more than once: list every group that this import created or extended
    title_groups: dict[str, dict[str, Any]] = {}
    for row_no, row in enumerate(ws_cand.iter_rows(min_row=2, values_only=True), start=2):
        rec_id, year, title, doi = (
            row[col.get(h, pos)] for h, pos in (("Record_ID", 0), ("Year", 4), ("Title", 5), ("DOI", 7))
        )
        tkey = normalize_title(title)
        if not tkey:
            continue
        group = title_groups.setdefault(tkey, {"title": str(title), "records": [], "last_row": row_no})
        group["records"].append(
            {"record_id": str(rec_id or ""), "year": str(year or "")[:4], "doi": normalize_doi(doi)}
        )
        group["last_row"] = row_no
    first_new_row = ws_cand.max_row - len(unique_records) + 1
    same_title_records = [
        {"title": g["title"], "records": g["records"]}
        for g in title_groups.values()
        if len(g["records"]) > 1 and g["last_row"] >= first_new_row
    ]

    # Update Flow sheet Assembling counts
    ws_flow = wb[preset.sheet_flow]
    flow_row_map = {ws_flow.cell(r, 1).value: r for r in range(2, ws_flow.max_row + 1)}
    flow_total = 0
    for pkey in PATHWAY_KEYS:
        count = pathway_unique[pkey]
        if not reset_existing:
            # Counts entered by hand may exceed the logged rows (e.g., a team seed corpus never imported)
            recorded = _flow_count(ws_flow, flow_row_map[pkey]) if pkey in flow_row_map else 0
            count += max(recorded, logged_rows[pkey])
        if pkey in flow_row_map:
            ws_flow.cell(flow_row_map[pkey], 3).value = count
        flow_total += count
    if "total_unique_screened" in flow_row_map:
        ws_flow.cell(flow_row_map["total_unique_screened"], 3).value = flow_total
    style_sheet(ws_flow, {1: 28, 2: 58, 3: 12, 4: 16, 5: 36})
    wb.save(log_path)

    result: dict[str, Any] = {
        "status": "ok",
        "files_processed": len(export_files),
        "raw_records_total": sum(pathway_raw.values()),
        "duplicates_removed": duplicates_removed,
        "unique_records_total": sum(pathway_unique.values()),
        "flow_total_unique_screened": flow_total,
        "pathway_raw_counts": pathway_raw,
        "pathway_unique_counts": pathway_unique,
        "same_title_records": same_title_records,
        "search_log_updated": str(log_path),
    }
    if same_title_records:
        result["warning"] = (
            f"{len(same_title_records)} title(s) occur in more than one record, and each record is counted "
            "separately. Check `same_title_records`: if the records report the same study (e.g., a preprint "
            "and its journal version), exclude all but one."
        )
    if detect_near_duplicates:
        near_dup = find_near_duplicate_records(
            unique_records,
            threshold=near_dup_threshold,
            use_embeddings=use_embeddings,
            timeout_seconds=timeout_seconds,
        )
        result["near_duplicate_candidates"] = near_dup["pairs"]
        result["near_duplicate_method"] = near_dup["method"]
    return result


def _flow_count(ws_flow: Any, row: int) -> int:
    """Read one count of the Flow sheet; a formula or text there cannot be used."""
    cell = ws_flow.cell(row, 3)
    try:
        count = int(cell.value or 0)
        if count != (cell.value or 0) and not isinstance(cell.value, str):
            raise ValueError("fraction")
        return count
    except (TypeError, ValueError):
        raise ValueError(
            f"Cell {cell.coordinate} on sheet '{ws_flow.title}' of the search log holds {cell.value!r}, but a whole "
            "number is needed there. Replace it with the number itself (not a formula) and try again. Nothing "
            "was saved."
        ) from None


def reconcile_flow_counts(
    project_dir: str,
    counts_override: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Update (optional) and strictly verify SPAR-4-SLR / PRISMA 2020 5-pathway flow arithmetic."""
    root = Path(project_dir).resolve()
    cfg = ProjectConfig.load(root)
    preset = cfg.preset()
    log_path = cfg.resolve_path(root, "search_log_file")

    wb = openpyxl.load_workbook(log_path)
    ws_flow = wb[preset.sheet_flow]
    row_map = {ws_flow.cell(r, 1).value: r for r in range(2, ws_flow.max_row + 1)}

    if counts_override:
        for k, v in counts_override.items():
            if k not in row_map:
                raise ValueError(f"Unknown flow key '{k}'. Valid keys: {list(row_map)}")
            ws_flow.cell(row_map[k], 3).value = int(v)

    vals = {k: _flow_count(ws_flow, r) for k, r in row_map.items()}
    p_sum = sum(vals.get(k, 0) for k in PATHWAY_KEYS)

    checks = [
        {
            "equation": "assembling_5_pathway_sum",
            "expression": f"{p_sum} == {vals['total_unique_screened']}",
            "passed": p_sum == vals["total_unique_screened"],
        },
        {
            "equation": "title_abstract_screening",
            "expression": (
                f"{vals['total_unique_screened']} - {vals['excluded_title_abstract']} "
                f"== {vals['candidates_passing_ta']}"
            ),
            "passed": (vals["total_unique_screened"] - vals["excluded_title_abstract"])
            == vals["candidates_passing_ta"],
        },
        {
            "equation": "fulltext_retrieval",
            "expression": (
                f"{vals['candidates_passing_ta']} - {vals['unretrieved_fulltext']} "
                f"== {vals['fulltext_assessed']}"
            ),
            "passed": (vals["candidates_passing_ta"] - vals["unretrieved_fulltext"])
            == vals["fulltext_assessed"],
        },
        {
            "equation": "fulltext_eligibility_assessing",
            "expression": (
                f"{vals['fulltext_assessed']} - {vals['excluded_fulltext']} "
                f"== {vals['final_core_corpus']}"
            ),
            "passed": (vals["fulltext_assessed"] - vals["excluded_fulltext"])
            == vals["final_core_corpus"],
        },
    ]

    if counts_override:  # saved last, so that an error above changes nothing
        wb.save(log_path)

    all_passed = all(c["passed"] for c in checks)
    return {
        "status": "PASS" if all_passed else "FAIL",
        "framework": cfg.framework,
        "counts": vals,
        "checks": checks,
    }
