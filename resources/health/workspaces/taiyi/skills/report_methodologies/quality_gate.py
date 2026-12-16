"""Semantic evidence gate for formal subsystem health-score reports."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from .models import NormalizedTelemetryData, TelemetryMetric
from .parameter_registry import get_critical_codes


MIN_KEY_METRIC_COVERAGE = 80.0
MIN_VALID_SERIES = 1
MIN_SAMPLES_PER_SERIES = 3
MIN_TIME_COVERAGE = 80.0


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _range_values(value: Any) -> tuple[Optional[datetime], Optional[datetime]]:
    if not isinstance(value, dict):
        return None, None
    return (
        _parse_time(value.get("开始时间") or value.get("start_time") or value.get("start")),
        _parse_time(value.get("结束时间") or value.get("end_time") or value.get("end")),
    )


def _valid_sample_count(metric: TelemetryMetric) -> int:
    # First try samples (time-series), fallback to value_counts (Q01 bucket stats)
    sample_count = 0
    for sample in metric.samples:
        if not isinstance(sample, dict) or _parse_time(sample.get("time")) is None:
            continue
        try:
            float(sample.get("value"))
        except (TypeError, ValueError):
            continue
        sample_count += 1
    # If no time-series samples, derive from value_counts (each distinct value = one "sample")
    if sample_count == 0 and metric.value_counts:
        sample_count = sum(
            count for value, count in metric.value_counts.items()
            if value != "遥测代号"
        )
    return sample_count


def evaluate_quality_gate(telemetry: NormalizedTelemetryData) -> Dict[str, Any]:
    """Assess whether evidence supports a formal score, rather than a notice."""
    critical_codes = get_critical_codes(telemetry.scope)
    observed_codes = {metric.code for metric in telemetry.metrics if metric.code in critical_codes}
    key_metric_coverage = (
        round(len(observed_codes) / len(critical_codes) * 100, 1) if critical_codes else 0.0
    )
    valid_series = sum(
        1
        for metric in telemetry.metrics
        if metric.code in critical_codes and _valid_sample_count(metric) >= MIN_SAMPLES_PER_SERIES
    )
    request_start, request_end = _range_values(telemetry.metadata.get("request_time"))
    actual_start, actual_end = _range_values(telemetry.data_range)
    if request_start is None or request_end is None or actual_start is None or actual_end is None:
        time_coverage: Optional[float] = None
    elif request_end <= request_start or actual_end < actual_start:
        time_coverage = None
    else:
        overlap_start = max(request_start, actual_start)
        overlap_end = min(request_end, actual_end)
        overlap_seconds = max((overlap_end - overlap_start).total_seconds(), 0.0)
        request_seconds = (request_end - request_start).total_seconds()
        time_coverage = round(overlap_seconds / request_seconds * 100, 1)

    reasons = []
    if not critical_codes:
        reasons.append("该分系统尚无已审定的关键指标基线，不能形成健康评分。")
    elif key_metric_coverage < MIN_KEY_METRIC_COVERAGE:
        reasons.append(
            f"关键指标覆盖率 {key_metric_coverage:.1f}% 低于 {MIN_KEY_METRIC_COVERAGE:.1f}%。"
        )
    if valid_series < MIN_VALID_SERIES:
        reasons.append(
            f"有效时序数量 {valid_series} 少于 {MIN_VALID_SERIES} 条；每条至少需 {MIN_SAMPLES_PER_SERIES} 个有效采样点。"
        )
    if time_coverage is None:
        reasons.append("请求时间或实际数据时间不可解析，无法核验时间覆盖率。")
    elif time_coverage < MIN_TIME_COVERAGE:
        reasons.append(
            f"请求/实际时间覆盖率 {time_coverage:.1f}% 低于 {MIN_TIME_COVERAGE:.1f}%。"
        )

    return {
        "passed": not reasons,
        "key_metric_coverage": key_metric_coverage,
        "key_metric_threshold": MIN_KEY_METRIC_COVERAGE,
        "critical_metric_count": len(critical_codes),
        "covered_critical_metric_count": len(observed_codes),
        "valid_series_count": valid_series,
        "minimum_series_count": MIN_VALID_SERIES,
        "minimum_samples_per_series": MIN_SAMPLES_PER_SERIES,
        "time_coverage": time_coverage,
        "time_coverage_threshold": MIN_TIME_COVERAGE,
        "reasons": reasons,
    }
