"""Stage 1c report files: one per screening run, plus a combined summary for sets screened in batches."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

from scholarflow_mcp.core.reliability import cohens_kappa_and_pabak

COMBINED_REPORT_NAME = "multi_agent_screening_combined.json"
_REPORT_NAME = re.compile(r"multi_agent_screening_report(?:_(\d+))?\.json")


def summarize_ai_agreement(decisions_a: list[str], decisions_b: list[str]) -> dict[str, Any] | None:
    """Agreement between the two AI coders, labelled so that it is not mistaken for human reliability."""
    if not decisions_a:
        return None
    return {
        **cohens_kappa_and_pabak(decisions_a, decisions_b),
        "is_human_interrater_reliability": False,
        "reporting_warning": (
            "AI-vs-AI inter-model triage agreement only. Do NOT report as human inter-rater reliability "
            "in a manuscript Methods section; use Stage 5a/5b (export_blinded_coder_workbook + "
            "compute_interrater_reliability) for blinded human co-coder reliability."
        ),
    }


def write_new_report(folder: Path, report: dict[str, Any]) -> Path:
    """Save the report under a free name, so that screening in batches keeps the report of every batch."""
    text = json.dumps(report, indent=2, ensure_ascii=False)
    number = 1
    while True:
        suffix = "" if number == 1 else f"_{number}"
        path = folder / f"multi_agent_screening_report{suffix}.json"
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write(text)
            return path
        except FileExistsError:
            number += 1


def _saved_reports(folder: Path) -> list[Path]:
    """Report files in the order in which they were written."""
    numbered = [(int(m.group(1) or 1), p) for p in folder.iterdir() if (m := _REPORT_NAME.fullmatch(p.name))]
    return [path for _, path in sorted(numbered)]


def _has_verdict(row: dict[str, Any]) -> bool:
    """True when the coders answered. A disagreement counts, also if the Adjudicator call failed."""
    return row.get("agreed") is not None or "preview_rule" in row


def combine_reports(folder: Path, setup: dict[str, Any]) -> dict[str, Any]:
    """Add up every saved run that used the same `setup` (mode, models, questions and criteria).

    The first verdict on a record stands. A later run only fills in records whose model call had failed;
    otherwise screening a record again could replace a disagreement with a chance agreement.
    """
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    combined_files: list[str] = []
    other_files: list[str] = []
    repeated: list[str] = []
    for path in _saved_reports(folder):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            same_setup = saved.get("screening_setup") == setup
            results = [(str(row["record_id"]), str(row["title"]), row) for row in saved["results"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            other_files.append(path.name)
            continue
        if not same_setup:
            other_files.append(path.name)
            continue
        combined_files.append(path.name)
        for record_id, title, row in results:
            key = (record_id, " ".join(title.casefold().split()))
            if key not in rows or (not _has_verdict(rows[key]) and _has_verdict(row)):
                rows[key] = {**row, "report": path.name}
            elif _has_verdict(row):
                repeated.append(record_id)

    records = list(rows.values())
    titles_per_id = Counter(record_id for record_id, _ in rows)
    pairs = [(r["coder_a"]["decision"], r["coder_b"]["decision"]) for r in records if r.get("agreed") is not None]

    def count(decision: str) -> int:
        return sum(1 for r in records if r["provisional_decision"] == decision)

    combined: dict[str, Any] = {
        "reports_combined": combined_files,
        "reports_not_combined": other_files,
        "summary": {
            "total_records": len(records),
            "provisional_included_count": count("INCLUDE"),
            "provisional_excluded_count": count("EXCLUDE"),
            "unresolved_count": count("NEEDS_HUMAN_REVIEW"),
            "needs_human_review_count": sum(1 for r in records if r["requires_human_confirmation"]),
            "disagreements_count": sum(1 for r in records if r.get("agreed") is False),
            "adjudicated_count": sum(1 for r in records if r.get("adjudicator") is not None),
        },
        "ai_inter_model_agreement": summarize_ai_agreement([a for a, _ in pairs], [b for _, b in pairs]),
        "rerun_record_ids": [r["record_id"] for r in records if not _has_verdict(r)],
        "repeated_record_ids": sorted(set(repeated)),
        "shared_record_ids": sorted(record_id for record_id, n in titles_per_id.items() if n > 1),
    }
    table = [
        {
            key: r.get(key)
            for key in (
                "record_id",
                "title",
                "provisional_decision",
                "provisional_exclusion_code",
                "agreed",
                "requires_human_confirmation",
                "report",
            )
        }
        for r in records
    ]
    target = folder / COMBINED_REPORT_NAME
    draft = target.with_suffix(f".{os.getpid()}.tmp")
    draft.write_text(
        json.dumps({**combined, "screening_setup": setup, "records": table}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    try:
        os.replace(draft, target)
    except OSError:
        draft.unlink(missing_ok=True)
        raise
    return {"path": str(target), **combined}


def combined_warning(combined: dict[str, Any]) -> str:
    """Say what could make the combined counts wrong; empty when nothing does."""
    parts = []
    if combined["shared_record_ids"]:
        parts.append(
            f"{len(combined['shared_record_ids'])} record ID(s) stand for different titles "
            f"({', '.join(combined['shared_record_ids'][:5])}). They are counted as separate records; give every "
            "record its own `record_id` in all batches."
        )
    if combined["repeated_record_ids"]:
        parts.append(
            f"{len(combined['repeated_record_ids'])} record(s) were screened again although they had a verdict "
            f"({', '.join(combined['repeated_record_ids'][:5])}). The first verdict counts."
        )
    if combined["reports_not_combined"]:
        parts.append(
            f"Not in `combined`: {', '.join(combined['reports_not_combined'][:5])}"
            f"{' and more' if len(combined['reports_not_combined']) > 5 else ''}. These reports used other models, "
            "questions or criteria, do not state them, or cannot be read."
        )
    return " ".join(parts)
