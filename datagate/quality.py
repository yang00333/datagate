"""Turn a Data-to-AI Foundations run report into quality evidence an agent can reason about.

The point: an agent should know not just *what* the data says, but how far to trust it:
when it was last validated, which checks passed, and what was held back and why.
"""

from __future__ import annotations

import json
from typing import Any

from .catalog import QualitySource


def _sum_reasons(sources: dict[str, Any]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for src in sources.values():
        for reason, n in (src.get("by_reason") or {}).items():
            totals[reason] = totals.get(reason, 0) + int(n)
    return totals


def summarize(source: QualitySource) -> dict[str, Any]:
    try:
        report = json.loads(source.report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "unknown", "note": "No readable quality report for this dataset."}

    profile = (report.get("profiles") or {}).get(source.profile)
    if profile is None:
        return {"status": "unknown", "note": f"The quality report has no profile '{source.profile}'."}

    sources = report.get("sources") or {}
    rows_read = sum(int(s.get("rows_read", 0)) for s in sources.values())
    rows_quarantined = sum(int(s.get("rows_quarantined", 0)) for s in sources.values())
    checks = profile.get("table_checks") or []

    return {
        "status": profile.get("status", "unknown"),
        "validated_at": report.get("as_of"),
        "pipeline": report.get("pipeline"),
        "time_range": profile.get("time_range"),
        "rows_delivered": profile.get("rows_delivered"),
        "checks": [
            {"check": c.get("check"), "passed": bool(c.get("passed")), "detail": c.get("detail", "")}
            for c in checks
        ],
        "all_checks_passed": all(bool(c.get("passed")) for c in checks),
        "held_back": {
            "source_rows_read": rows_read,
            "source_rows_quarantined": rows_quarantined,
            "source_reasons": _sum_reasons(sources),
            "delivery_rows_quarantined": profile.get("rows_quarantined", 0),
            "delivery_reasons": profile.get("by_reason") or {},
        },
        "handling_notes": profile.get("description", ""),
    }
