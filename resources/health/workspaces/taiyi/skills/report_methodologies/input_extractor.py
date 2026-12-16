"""Extract the minimum traceable telemetry evidence for a status assessment."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .adapters import normalize_raw_file


REPORT_INPUT_SCHEMA = "report_input_v1"


def _metric_payload(metric: Any, score_codes: set[str]) -> dict[str, Any]:
    return {
        "name": metric.name,
        "code": metric.code,
        "category": metric.category,
        "value_counts": metric.value_counts,
        "source_path": metric.source_path,
        "is_score_core": metric.code in score_codes,
    }


def extract_report_input(
    *,
    raw_path: str | Path,
    scope: str,
    output_path: str | Path,
    allowed_codes: Iterable[str] | None = None,
    include_metrics: bool = True,
    data_profile: str = "auto",
    preserve_all_metrics: bool = False,
    score_codes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Read a raw result once and write a compact, report-only handoff file.

    The compact file deliberately keeps value counts and anomaly timestamps for
    the selected telemetry only; it never embeds unrelated subsystems or the
    complete upstream raw payload.
    """
    source = Path(raw_path)
    destination = Path(output_path)
    normalized = normalize_raw_file(source, scope=scope, data_profile=data_profile)
    permitted = (
        None
        if preserve_all_metrics
        else set(allowed_codes) if allowed_codes is not None else None
    )
    scoring_codes = set(score_codes or ())
    metrics = (
        [
            metric
            for metric in normalized.metrics
            if preserve_all_metrics
            or (metric.code and (permitted is None or metric.code in permitted))
        ]
        if include_metrics or preserve_all_metrics
        else []
    )
    metric_codes = {metric.code for metric in metrics}
    anomalies = (
        (
            list(normalized.anomalies)
            if preserve_all_metrics
            else [event for event in normalized.anomalies if event.get("code") in metric_codes]
        )
        if include_metrics
        else list(normalized.anomalies)
    )
    payload = {
        "schema_version": REPORT_INPUT_SCHEMA,
        "source": {
            "raw_path": str(source),
            "raw_size_bytes": source.stat().st_size,
            "data_profile": normalized.profile,
        },
        "request": {"scope": scope},
        "data_range": normalized.data_range,
        "metadata": normalized.metadata,
        "telemetry": [_metric_payload(metric, scoring_codes) for metric in metrics],
        "anomalies": anomalies,
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"output_path": str(destination), "metric_count": len(metrics)}
