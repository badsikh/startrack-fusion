"""ClickHouse-backed discrete key telemetry summary for measurement status reports."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from .assessment_rule_registry import (
    AssessmentParameter,
    AssessmentRuleRegistry,
    DiscreteRule,
    load_assessment_rule_registry,
)
from .confidence import confidence_from_coverage
from .models import MetricAssessment, TelemetryMetric
from .thermal_key_telemetry import (
    DEFAULT_CONFIG,
    DEFAULT_TABLE,
    _identifier,
    _load_connection,
    _query_runner,
    _sql_literal,
    _time_sql,
)


MEASUREMENT_KEY_TELEMETRY_SCHEMA = "measurement_key_telemetry_v1"
MIN_SAMPLES_PER_SERIES = 3
MEASUREMENT_STATE_SERIES_CODES = frozenset(
    {
        "TMC009_b1",
        "TMC009_b2",
        "TMC009_b3",
        "TMC039_b1",
        "TMC039_b2",
        "TMC039_b3",
        "TMU106_b0",
    }
)
QueryRunner = Callable[[str], list[dict[str, Any]]]


class MeasurementKeyTelemetryError(RuntimeError):
    """Raised when measurement key telemetry cannot be aggregated safely."""


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def build_measurement_key_summary_query(
    *,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    parameters: Iterable[AssessmentParameter] | None = None,
) -> str:
    """Build one grouped state-text query for registry-declared measurement codes."""

    parameters = tuple(parameters or load_assessment_rule_registry(satellite).parameters("measurement"))
    codes = ", ".join(_sql_literal(parameter.code) for parameter in parameters)
    return f"""
SELECT
  param_code AS code,
  value_str AS state_text,
  count() AS sample_count,
  min(onboard_time_utc) AS first_time,
  max(onboard_time_utc) AS last_time
FROM {_identifier(table, 'ClickHouse 数据表名')}
WHERE id = {_sql_literal(satellite)}
  AND param_code IN ({codes})
  AND onboard_time_utc >= {_time_sql(start)}
  AND onboard_time_utc <= {_time_sql(end)}
GROUP BY param_code, value_str
ORDER BY param_code, value_str
""".strip()


def build_measurement_state_series_query(
    *,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
) -> str:
    """Build the bounded raw state-series query used only by selected report charts."""

    codes = ", ".join(_sql_literal(code) for code in sorted(MEASUREMENT_STATE_SERIES_CODES))
    return f"""
SELECT
  onboard_time_utc AS timestamp,
  param_code AS code,
  value_str AS state_text
FROM {_identifier(table, 'ClickHouse 数据表名')}
WHERE id = {_sql_literal(satellite)}
  AND param_code IN ({codes})
  AND onboard_time_utc >= {_time_sql(start)}
  AND onboard_time_utc <= {_time_sql(end)}
  AND value_str IS NOT NULL
  AND trimBoth(value_str) != ''
ORDER BY param_code, onboard_time_utc
""".strip()


def _state_text(row: dict[str, Any]) -> str | None:
    value = row.get("state_text")
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def attach_measurement_state_samples(
    payload: dict[str, Any],
    rows: Iterable[dict[str, Any]],
) -> None:
    """Attach ordered, nonempty state text samples for the four selected chart groups."""

    items = payload.get("items")
    if not isinstance(items, list):
        raise MeasurementKeyTelemetryError("测传关键遥测输入缺少项目列表")
    by_code = {
        item.get("code"): item
        for item in items
        if isinstance(item, dict) and item.get("code") in MEASUREMENT_STATE_SERIES_CODES
    }
    samples_by_code: dict[str, list[tuple[datetime, str]]] = {code: [] for code in by_code}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = row.get("code")
        if code not in samples_by_code:
            continue
        timestamp = _parse_time(row.get("timestamp"))
        state_text = _state_text(row)
        if timestamp is not None and state_text is not None:
            samples_by_code[str(code)].append((timestamp, state_text))
    for code, samples in samples_by_code.items():
        if samples:
            by_code[code]["state_samples"] = [
                {"time": timestamp.isoformat(), "state_text": state_text}
                for timestamp, state_text in sorted(samples)
            ]


def _item(
    parameter: AssessmentParameter,
    rows: list[dict[str, Any]],
    rule: DiscreteRule | None,
    *,
    database: str,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
) -> dict[str, Any]:
    raw_sample_count = sum(max(int(row.get("sample_count") or 0), 0) for row in rows)
    normal_count = abnormal_count = uncertain_count = state_sample_count = 0
    counts_by_value: dict[str, int] = {}
    first_times: list[datetime] = []
    last_times: list[datetime] = []
    for row in rows:
        count = max(int(row.get("sample_count") or 0), 0)
        if count == 0:
            continue
        value = _state_text(row)
        if value is None:
            continue
        state_sample_count += count
        counts_by_value[value] = counts_by_value.get(value, 0) + count
        if rule is not None:
            if rule.classify(value) == "normal":
                normal_count += count
            elif rule.classify(value) == "abnormal":
                abnormal_count += count
            else:
                uncertain_count += count
        first = _parse_time(row.get("first_time"))
        last = _parse_time(row.get("last_time"))
        if first is not None:
            first_times.append(first)
        if last is not None:
            last_times.append(last)
    if raw_sample_count == 0 or state_sample_count == 0:
        assessment_state, status, message = "missing", "数据缺失／未评价", "ClickHouse 未返回该项目样本。"
        valid_sample_count = 0
    elif rule is None:
        assessment_state = "provisional_normal"
        status = "暂定正常（暂无权威判据）"
        message = "ClickHouse 已返回状态文本；按暂定正常评分策略参与评分。"
        normal_count = state_sample_count
        valid_sample_count = state_sample_count
    elif uncertain_count:
        assessment_state, status, message = "uncertain", "解码不确定／未评价", "存在太乙判据注册表枚举集合以外的状态值。"
        valid_sample_count = normal_count + abnormal_count
    else:
        assessment_state = "evaluated"
        status = "正常" if abnormal_count == 0 else "需关注"
        message = ""
        valid_sample_count = normal_count + abnormal_count
    available = assessment_state in {"evaluated", "provisional_normal"}
    ratio = round(normal_count / valid_sample_count * 100, 1) if available else None
    value_counts = [
        {"value": value, "sample_count": counts_by_value[value]}
        for value in sorted(counts_by_value)
    ]
    return {
        "name": parameter.name,
        "code": parameter.code,
        "category": parameter.category,
        "rule_covered": rule is not None,
        "raw_sample_count": raw_sample_count,
        "value_counts": value_counts,
        "valid_sample_count": valid_sample_count,
        "normal_count": normal_count,
        "abnormal_count": abnormal_count,
        "uncertain_count": uncertain_count,
        "normal_ratio": ratio,
        "assessment_state": assessment_state,
        "status": status,
        "message": message,
        "first_time": min(first_times).isoformat() if first_times else None,
        "last_time": max(last_times).isoformat() if last_times else None,
        "trace": {
            "database": database,
            "table": table,
            "satellite": satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
    }


def aggregate_measurement_key_telemetry(
    *,
    query_runner: QueryRunner,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    database: str,
    table: str,
    registry: AssessmentRuleRegistry | None = None,
) -> dict[str, Any]:
    """Aggregate registry-declared measurement codes from a single ClickHouse query."""

    registry = registry or load_assessment_rule_registry(satellite)
    parameters = registry.parameters("measurement")
    rows = query_runner(
        build_measurement_key_summary_query(
            table=table,
            satellite=satellite,
            start=start,
            end=end,
            parameters=parameters,
        )
    )
    by_code: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        code = row.get("code")
        if code:
            by_code.setdefault(str(code), []).append(row)
    items = [
        _item(
            parameter,
            by_code.get(parameter.code, []),
            registry.rule_for(parameter.code, scope="measurement"),
            database=database,
            table=table,
            satellite=satellite,
            start=start,
            end=end,
        )
        for parameter in parameters
    ]
    evaluable = [item for item in items if item["rule_covered"]]
    return {
        "schema_version": MEASUREMENT_KEY_TELEMETRY_SCHEMA,
        "source": {"kind": "clickhouse", "database": database, "table": table},
        "request": {
            "satellite": satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
        "summary": {
            "expected_count": len(items),
            "found_count": sum(1 for item in items if item["raw_sample_count"] > 0),
            "evaluable_count": len(evaluable),
            "uncovered_count": len(items) - len(evaluable),
            "missing_codes": [item["code"] for item in items if item["raw_sample_count"] == 0],
        },
        "items": items,
    }


def _quality_gate(items: list[dict[str, Any]]) -> dict[str, Any]:
    """质量门：仅校验最低单序列样本数 MIN_SAMPLES_PER_SERIES。
    
    仅对有数据返回的序列（assessment_state 不是 missing）做门槛检查，
    缺失序列不计入门槛失败原因。
    """
    critical = items
    covered = [
        item
        for item in critical
        if item.get("assessment_state") in {"evaluated", "provisional_normal"}
        and int(item.get("valid_sample_count") or 0) >= MIN_SAMPLES_PER_SERIES
    ]
    data_present = [
        item
        for item in critical
        if item.get("assessment_state") != "missing"
    ]
    coverage = round(len(covered) / len(critical) * 100, 1) if critical else 0.0
    reasons = []
    below_threshold = [
        item["code"]
        for item in data_present
        if int(item.get("valid_sample_count") or 0) < MIN_SAMPLES_PER_SERIES
    ]
    if below_threshold:
        reasons.append(
            f"以下序列有效样本数不足 {MIN_SAMPLES_PER_SERIES} 条：{', '.join(below_threshold)}"
        )
    return {
        "passed": not reasons,
        "critical_metric_count": len(critical),
        "covered_critical_metric_count": len(covered),
        "key_metric_coverage": coverage,
        "minimum_samples_per_series": MIN_SAMPLES_PER_SERIES,
        "reasons": reasons,
    }


def query_measurement_key_telemetry(
    *,
    output_path: str | Path,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict[str, Any]:
    """Query ClickHouse once and persist the report-only measurement summary."""

    connection, table = _load_connection(config_path)
    client = None
    try:
        client, query_runner = _query_runner(connection)
        payload = aggregate_measurement_key_telemetry(
            query_runner=query_runner,
            satellite=satellite,
            start=start,
            end=end,
            database=str(connection["database"]),
            table=table or DEFAULT_TABLE,
        )
        attach_measurement_state_samples(
            payload,
            query_runner(
                build_measurement_state_series_query(
                    table=table or DEFAULT_TABLE,
                    satellite=satellite,
                    start=start,
                    end=end,
                )
            ),
        )
    finally:
        if client is not None:
            client.close()
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def assessments_from_measurement_key_telemetry(
    payload: dict[str, Any],
) -> tuple[list[TelemetryMetric], list[MetricAssessment], dict[str, object]]:
    """Convert ClickHouse discrete aggregation into report-only assessments and health."""

    if payload.get("schema_version") != MEASUREMENT_KEY_TELEMETRY_SCHEMA:
        raise MeasurementKeyTelemetryError("测传关键遥测输入 schema 不匹配")
    items = payload.get("items")
    request = payload.get("request", {})
    satellite = request.get("satellite") if isinstance(request, dict) else None
    if not isinstance(satellite, str) or not satellite:
        raise MeasurementKeyTelemetryError("测传关键遥测输入缺少卫星 ID")
    expected_count = len(load_assessment_rule_registry(satellite).parameters("measurement"))
    if not isinstance(items, list) or len(items) != expected_count:
        raise MeasurementKeyTelemetryError(f"测传关键遥测输入必须覆盖注册表声明的 {expected_count} 项")
    quality_gate = _quality_gate(items)
    metrics: list[TelemetryMetric] = []
    assessments: list[MetricAssessment] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("code") or not item.get("name"):
            raise MeasurementKeyTelemetryError("测传关键遥测项缺少名称或代号")
        metric = TelemetryMetric(
            name=str(item["name"]),
            code=str(item["code"]),
            category=str(item.get("category") or "测传"),
            value_counts={
                str(entry["value"]): int(entry["sample_count"])
                for entry in item.get("value_counts", [])
                if isinstance(entry, dict)
                and "value" in entry
                and "sample_count" in entry
            },
            samples=[
                dict(sample)
                for sample in item.get("state_samples", [])
                if isinstance(sample, dict)
            ],
            source_path="clickhouse:measurement_key_telemetry",
        )
        assessments.append(
            MetricAssessment(
                metric=metric,
                status=str(item.get("status") or "未评价"),
                assessment_state=str(item.get("assessment_state") or "missing"),
                sample_count=int(item.get("valid_sample_count") or 0),
                normal_count=int(item.get("normal_count") or 0),
                abnormal_count=int(item.get("abnormal_count") or 0),
                normal_ratio=(
                    float(item["normal_ratio"])
                    if item.get("assessment_state") in {"evaluated", "provisional_normal"}
                    and item.get("normal_ratio") is not None
                    else None
                ),
                rule_source=(
                    f"registry:{satellite}/measurement"
                    if item.get("rule_covered")
                    else None
                ),
                unclassified_count=int(item.get("uncertain_count") or 0),
                message=str(item.get("message") or ""),
            )
        )
        metrics.append(metric)
    evaluated = [
        assessment
        for assessment in assessments
        if assessment.assessment_state in {"evaluated", "provisional_normal"}
        and assessment.sample_count >= MIN_SAMPLES_PER_SERIES
    ]
    if not quality_gate["passed"]:
        health: dict[str, object] = {
            "score": None,
            "coverage_ratio": float(quality_gate["key_metric_coverage"]),
            "confidence": "未评价",
            "risk_level": "数据不足",
            "quality_gate": quality_gate,
        }
    else:
        score = round(sum(item.normal_ratio or 0.0 for item in evaluated) / len(evaluated), 1)
        health = {
            "score": score,
            "coverage_ratio": float(quality_gate["key_metric_coverage"]),
            "confidence": confidence_from_coverage(
                score, float(quality_gate["key_metric_coverage"])
            ),
            "risk_level": "低" if score >= 70 else "中" if score >= 50 else "高",
            "quality_gate": quality_gate,
        }
    return metrics, assessments, health
