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
    """Save the report under a new name, so that screening in batches keeps the report of every batch.

    The number follows the highest one in the folder. A gap, left by a report that was moved away, is not
    filled: the numbers give the order of the runs, and the first verdict on a record counts.
    """
    text = json.dumps(report, indent=2, ensure_ascii=False)
    number = max((n for n, _ in _numbered_reports(folder)), default=0) + 1
    while True:
        suffix = "" if number == 1 else f"_{number}"
        path = folder / f"multi_agent_screening_report{suffix}.json"
        try:
            with path.open("x", encoding="utf-8") as handle:
                handle.write(text)
            return path
        except FileExistsError:
            number += 1


def _numbered_reports(folder: Path) -> list[tuple[int, Path]]:
    """Report files with their number, in the order in which they were written."""
    return sorted((int(m.group(1) or 1), p) for p in folder.iterdir() if (m := _REPORT_NAME.fullmatch(p.name)))


def _saved_reports(folder: Path) -> list[Path]:
    return [path for _, path in _numbered_reports(folder)]


def _has_verdict(row: dict[str, Any]) -> bool:
    """True when the coders answered. A disagreement counts, also if the Adjudicator call failed."""
    return row.get("agreed") is not None or "preview_rule" in row


def _checked(row: dict[str, Any]) -> dict[str, Any]:
    """Return a saved row, or raise when it lacks a field that the totals need."""
    needed = [row["requires_human_confirmation"]]
    if row.get("agreed") is not None:
        needed += [row["coder_a"]["decision"], row["coder_b"]["decision"]]
    if None in needed or row["provisional_decision"] not in {"INCLUDE", "EXCLUDE", "NEEDS_HUMAN_REVIEW"}:
        raise ValueError("incomplete row")
    return row


def combine_reports(folder: Path, setup: dict[str, Any]) -> dict[str, Any]:
    """Add up every saved run that used the same `setup` (mode, models, questions and criteria).

    The first verdict on a record stands. A later run only fills in records whose model call had failed;
    otherwise screening a record again could replace a disagreement with a chance agreement.

    `left_out_record_ids` lists the records found only in runs with another setup. The totals do not have them.
    """
    rows: dict[tuple[str, str], dict[str, Any]] = {}
    combined_files: list[str] = []
    other_files: list[str] = []
    unreadable_files: list[str] = []
    other_keys: dict[tuple[str, str], None] = {}  # a dict keeps the order
    repeated: list[str] = []
    thresholds: set[float] = set()
    for path in _saved_reports(folder):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            same_setup = saved.get("screening_setup") == setup
            results = [
                ((str(row["record_id"]), " ".join(str(row["title"]).casefold().split())), _checked(row))
                for row in saved["results"]
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            other_files.append(path.name)
            unreadable_files.append(path.name)
            continue
        if not same_setup:
            other_files.append(path.name)
            other_keys.update(dict.fromkeys(key for key, _ in results))
            continue
        combined_files.append(path.name)
        if isinstance(threshold := saved.get("confidence_review_threshold"), int | float):
            thresholds.add(threshold)
        for key, row in results:
            if key not in rows or (not _has_verdict(rows[key]) and _has_verdict(row)):
                rows[key] = {**row, "report": path.name}
            elif _has_verdict(row):
                repeated.append(key[0])

    records = list(rows.values())
    left_out = [record_id for record_id, title in other_keys if (record_id, title) not in rows]
    titles_per_id = Counter(record_id for record_id, _ in rows)
    pairs = [(r["coder_a"]["decision"], r["coder_b"]["decision"]) for r in records if r.get("agreed") is not None]

    def count(decision: str) -> int:
        return sum(1 for r in records if r["provisional_decision"] == decision)

    combined: dict[str, Any] = {
        "reports_combined": combined_files,
        "reports_not_combined": other_files,
        "unreadable_reports": unreadable_files,
        "confidence_review_thresholds": sorted(thresholds),
        "summary": {
            "total_records": len(records),
            "left_out_records_count": len(left_out),
            "provisional_included_count": count("INCLUDE"),
            "provisional_excluded_count": count("EXCLUDE"),
            "unresolved_count": count("NEEDS_HUMAN_REVIEW"),
            "needs_human_review_count": sum(1 for r in records if r["requires_human_confirmation"]),
            "disagreements_count": sum(1 for r in records if r.get("agreed") is False),
            "adjudicated_count": sum(1 for r in records if r.get("adjudicator") is not None),
        },
        "ai_inter_model_agreement": summarize_ai_agreement([a for a, _ in pairs], [b for _, b in pairs]),
        "rerun_record_ids": [r["record_id"] for r in records if not _has_verdict(r)],
        "left_out_record_ids": left_out,
        "repeated_record_ids": sorted(set(repeated)),
        "shared_record_ids": sorted(record_id for record_id, n in titles_per_id.items() if n > 1),
    }
    warning = combined_warning(combined)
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
        json.dumps(
            {"warning": warning or None, **combined, "screening_setup": setup, "records": table},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        os.replace(draft, target)
    except OSError:
        draft.unlink(missing_ok=True)
        raise
    return {"path": str(target), **combined}


def _first_five(names: list[str]) -> str:
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def combined_warning(combined: dict[str, Any]) -> str:
    """Say what could make the combined counts wrong; empty when nothing does."""
    parts = []
    if left_out := combined["left_out_record_ids"]:
        readable = [name for name in combined["reports_not_combined"] if name not in combined["unreadable_reports"]]
        parts.append(
            f"INCOMPLETE TOTALS: `combined` counts {combined['summary']['total_records']} record(s) and leaves out "
            f"{len(left_out)} record(s) ({_first_five(left_out)}) that were screened only with other models, "
            f"questions or criteria, or in reports that do not state them ({_first_five(readable)}). If they belong "
            "to this set, do not use these totals for `reconcile_flow_counts` or a manuscript; screen the whole set "
            "with exactly the same models, questions and criteria."
        )
    if unreadable := combined["unreadable_reports"]:
        parts.append(
            f"The totals in `combined` may be incomplete: {len(unreadable)} report(s) cannot be read "
            f"({_first_five(unreadable)})."
        )
    if shared := combined["shared_record_ids"]:
        parts.append(
            f"{len(shared)} record ID(s) stand for different titles ({_first_five(shared)}). They are counted as "
            "separate records, so the totals are too high if only a title was corrected. Give every record its own "
            "`record_id` in all batches."
        )
    if len(thresholds := combined["confidence_review_thresholds"]) > 1:
        parts.append(
            "The runs in `combined` used different values of `confidence_review_threshold` "
            f"({', '.join(map(str, thresholds))}), so `needs_human_review_count` does not follow one rule. Use the "
            "same value in all batches."
        )
    if repeated := combined["repeated_record_ids"]:
        parts.append(
            f"{len(repeated)} record(s) were screened again although they had a verdict ({_first_five(repeated)}). "
            "The first verdict counts."
        )
    return " ".join(parts)
