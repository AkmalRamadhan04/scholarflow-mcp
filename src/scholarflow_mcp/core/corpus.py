"""Stage 3: Non-destructive physical corpus routing, PyMuPDF readability check & 1-to-1 reading notes."""

from __future__ import annotations

import csv
import filecmp
import os
import re
import shutil
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pymupdf

from scholarflow_mcp.config import ProjectConfig, resolve_inside

VALID_DESTINATIONS = {
    "core": "core_dir",
    "excluded": "excluded_dir",
    "background": "background_dir",
    "methodology": "methodology_dir",
    "regulation": "regulation_dir",
    "misfiltered": "misfiltered_dir",
}


def check_pdf_readability(pdf_path: Path) -> tuple[bool, int, str]:
    """Verify that a PDF opens cleanly via PyMuPDF and has >= 1 page."""
    try:
        doc = pymupdf.open(pdf_path)
        pages = len(doc)
        doc.close()
        if pages < 1:
            return False, 0, "PDF has 0 pages"
        return True, pages, "ok"
    except Exception as exc:
        return False, 0, f"{type(exc).__name__}: {exc}"


def _safe_move(src: Path, dst: Path) -> str:
    if not src.exists():
        if dst.exists():
            return "already_moved"
        raise FileNotFoundError(f"Source file not found: {src}")
    if dst.exists() and not filecmp.cmp(src, dst, shallow=False):
        raise FileExistsError(f"A different file already exists at: {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(src, os.stat(src).st_mode | stat.S_IWUSR | stat.S_IRUSR)
    shutil.move(str(src), str(dst))
    return "moved"


def _sanitize_slug(text: str, max_len: int = 24) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", text or "")
    return cleaned[:max_len] or "Study"


def _render_reading_note(item: dict[str, Any], language: str, include_ado_tcm: bool) -> str:
    code = item.get("study_code", "S01")
    authors = item.get("authors", "Unknown")
    year = item.get("year", "n.d.")
    title = item.get("title", "Untitled")
    doi = item.get("doi", "-")
    cluster = item.get("paradigm_cluster", "Pending")
    method_code = item.get("method_code", "Pending")
    findings = item.get("key_findings", "_To be completed after full-text extraction._")

    if language == "id":
        lines = [
            f"# [{code}] {authors} ({year}) — {title}",
            "",
            f"- **Kode Studi:** `{code}`",
            f"- **DOI / Tautan:** {doi}",
            f"- **Klaster Paradigma:** {cluster}",
            f"- **Kode Tertutup Metode:** {method_code}",
            "",
            "## Ringkasan Metodologi & Temuan Utama",
            str(findings),
            "",
        ]
        if include_ado_tcm:
            lines.extend(
                [
                    "## Ekstraksi ADO–TCM",
                    f"- **Antecedents (A):** {item.get('ado_antecedents', '-')}",
                    f"- **Decisions (D):** {item.get('ado_decisions', '-')}",
                    f"- **Outcomes (O):** {item.get('ado_outcomes', '-')}",
                    f"- **Theories (T):** {item.get('tcm_theories', '-')}",
                    f"- **Contexts (C):** {item.get('tcm_contexts', '-')}",
                    f"- **Methods (M):** {item.get('tcm_methods_detail', '-')}",
                    "",
                ]
            )
    else:
        lines = [
            f"# [{code}] {authors} ({year}) — {title}",
            "",
            f"- **Study Code:** `{code}`",
            f"- **DOI / Link:** {doi}",
            f"- **Paradigm Cluster:** {cluster}",
            f"- **Closed Method Code:** {method_code}",
            "",
            "## Methodology & Key Findings",
            str(findings),
            "",
        ]
        if include_ado_tcm:
            lines.extend(
                [
                    "## ADO–TCM Extraction",
                    f"- **Antecedents (A):** {item.get('ado_antecedents', '-')}",
                    f"- **Decisions (D):** {item.get('ado_decisions', '-')}",
                    f"- **Outcomes (O):** {item.get('ado_outcomes', '-')}",
                    f"- **Theories (T):** {item.get('tcm_theories', '-')}",
                    f"- **Contexts (C):** {item.get('tcm_contexts', '-')}",
                    f"- **Methods (M):** {item.get('tcm_methods_detail', '-')}",
                    "",
                ]
            )
    return "\n".join(lines)


def route_corpus_files(
    project_dir: str,
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Non-destructively route files from `2_Unclassified` into core/excluded/background/misfiltered.

    Each item in `decisions` has:
        - `source_filename`: filename inside `2_Unclassified` (or absolute path)
        - `destination`: one of `core`, `excluded`, `background`, `methodology`, `regulation`, `misfiltered`
        - `study_code`: required for `core` (e.g., `"S01"`)
        - `target_filename`: optional explicit target filename inside the destination folder; auto-generated if
          omitted. For `core`, the study code is put in front when it is not there yet.
        - `authors`, `year`, `title`, `doi`, `exclusion_code`, `reason`, `paradigm_cluster`, `method_code`, etc.

    Existing reading notes are kept as they are. A file whose target name is already taken by a
    different file stays where it is and is reported in `name_conflicts`. When a source file is missing but
    its target exists, the decision counts as sent again (`already_moved`) and is listed in `sources_not_found`.
    """
    root = Path(project_dir).resolve()
    cfg = ProjectConfig.load(root)
    unclass_dir = cfg.resolve_path(root, "unclassified_dir")
    notes_dir = cfg.resolve_path(root, "reading_notes_dir")
    excl_md = cfg.resolve_path(root, "excluded_log_md")
    manifest_csv = cfg.resolve_path(root, "misfiltered_manifest_csv")

    routed: list[dict[str, Any]] = []
    corrupt_files: list[dict[str, str]] = []
    name_conflicts: list[dict[str, str]] = []
    sources_not_found: list[dict[str, str]] = []
    notes_created: list[str] = []
    notes_preserved: list[str] = []

    for item in decisions:
        dest_key = str(item.get("destination", "")).lower().strip()
        if dest_key not in VALID_DESTINATIONS:
            raise ValueError(
                f"Invalid destination '{dest_key}'. Choose from {sorted(VALID_DESTINATIONS)}."
            )
        if not item.get("source_filename"):
            raise ValueError("Every item in `decisions` needs a `source_filename`.")
        src_raw = str(item["source_filename"])
        src_path = Path(src_raw) if Path(src_raw).is_absolute() else (unclass_dir / src_raw)

        # Validate PDF readability before routing into core
        if src_path.exists() and src_path.suffix.lower() == ".pdf":
            ok, pages, msg = check_pdf_readability(src_path)
            if not ok:
                corrupt_files.append({"file": str(src_path), "error": msg})
                if dest_key == "core":
                    continue
        else:
            pages = 0

        dest_dir = cfg.resolve_path(root, VALID_DESTINATIONS[dest_key])
        study_code = str(item.get("study_code", "")).strip()
        if dest_key == "core" and not study_code:
            raise ValueError(f"`study_code` is required when routing '{src_path.name}' to 'core'.")

        first_auth = str(item.get("authors", "Author")).split(";")[0].split(",")[0].strip()
        yr = str(item.get("year") or "nd")
        if digits := re.search(r"\d{4}", yr):  # also "[2020]" and "c. 2020"
            yr = digits.group()
        else:
            yr = re.sub(r'[\\/:*?"<>|]', "", yr)[:4].strip() or "nd"  # "n/a" must not make a folder
        study_stem = f"{study_code}_{_sanitize_slug(first_auth)}_{yr}"
        if item.get("target_filename"):
            target_name = str(item["target_filename"])
            folder, slash, name = target_name.replace("\\", "/").rpartition("/")
            if dest_key == "core" and not name.startswith((f"{study_code}_", f"{study_code}.")):
                # The integrity audit links a core file to its study by the code in front
                target_name = f"{folder}{slash}{study_code}_{name}"
        elif study_code:
            target_name = f"{study_stem}{src_path.suffix or '.pdf'}"
        else:
            target_name = src_path.name

        # Resolve every output path before moving anything
        dst_path = resolve_inside(dest_dir, target_name)
        note_path = resolve_inside(notes_dir, f"{study_stem}.md") if dest_key == "core" else None
        try:
            move_status = _safe_move(src_path, dst_path)
        except FileExistsError:
            name_conflicts.append({"file": str(src_path), "existing_target": str(dst_path)})
            continue
        if move_status == "already_moved":
            sources_not_found.append({"file": str(src_path), "existing_target": str(dst_path)})

        note_rel = ""
        if note_path is not None:
            note_rel = str(note_path.relative_to(cfg.resolve_path(root, "extraction_dir"))).replace("\\", "/")
            if note_path.exists():
                notes_preserved.append(note_rel)
            else:
                note_path.parent.mkdir(parents=True, exist_ok=True)
                note_path.write_text(
                    _render_reading_note(item, cfg.language, cfg.include_ado_tcm),
                    encoding="utf-8",
                )
                notes_created.append(note_rel)
        elif dest_key == "excluded":
            excl_code = item.get("exclusion_code", "E1")
            reason = item.get("reason", "Excluded after full-text review.")
            entry = (
                f"- **{study_code or target_name}** — {item.get('authors', '')} ({item.get('year', '')}): "
                f"*{item.get('title', target_name)}* | **Code:** `{excl_code}` | **Reason:** {reason}\n"
            )
            logged = excl_md.read_text(encoding="utf-8", errors="replace") if excl_md.exists() else ""
            if f"\n{entry}" not in f"\n{logged}\n":  # a re-sent decision is already logged
                with excl_md.open("a", encoding="utf-8") as f:
                    f.write(entry)
        elif dest_key == "misfiltered":
            manifest_csv.parent.mkdir(parents=True, exist_ok=True)
            source = item.get("original_source", "search_import")
            reason = item.get("reason", "Out-of-topic misfiltered query result")
            manifest_row = ["" if v is None else str(v) for v in (target_name, source, reason)]
            write_header = not manifest_csv.exists() or manifest_csv.stat().st_size == 0
            logged_rows: list[list[str]] = []
            if not write_header:
                with manifest_csv.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    logged_rows = [r[:3] for r in csv.reader(f)]
            if manifest_row not in logged_rows:  # a re-sent decision is already logged
                with manifest_csv.open("a", encoding="utf-8", newline="") as f:
                    writer = csv.writer(f)
                    if write_header:
                        writer.writerow(["filename", "original_source", "reason", "archived_at"])
                    writer.writerow([*manifest_row, datetime.now(UTC).isoformat(timespec="seconds")])

        routed.append(
            {
                "study_code": study_code,
                "destination": dest_key,
                "status": move_status,
                "target_path": str(dst_path.relative_to(root)),
                "pdf_pages": pages,
                "reading_note_rel": note_rel,
            }
        )

    status = "ok"
    if corrupt_files:
        status = "partial_with_corrupt_pdfs"
    elif name_conflicts:
        status = "partial_with_name_conflicts"

    result: dict[str, Any] = {
        "status": status,
        "routed_count": len(routed),
        "notes_created_count": len(notes_created),
        "notes_preserved_count": len(notes_preserved),
        "corrupt_pdfs_count": len(corrupt_files),
        "name_conflicts_count": len(name_conflicts),
        "routed": routed,
        "corrupt_pdfs": corrupt_files,
        "name_conflicts": name_conflicts,
        "sources_not_found": sources_not_found,
    }
    if sources_not_found:
        names = ", ".join(Path(s["file"]).name for s in sources_not_found[:5])
        more = f" and {len(sources_not_found) - 5} more" if len(sources_not_found) > 5 else ""
        result["warning"] = (
            f"{len(sources_not_found)} source file(s) do not exist ({names}{more}), but a file with the target name "
            "does, so nothing was moved. That is normal when a decision is sent again. Otherwise check "
            "`source_filename` in `sources_not_found`: it may be misspelled."
        )
    return result
