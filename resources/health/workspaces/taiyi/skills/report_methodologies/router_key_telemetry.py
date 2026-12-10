"""Same-window ClickHouse evidence for the SCS-01-01 onboard router."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from math import isfinite
from pathlib import Path
from typing import Any, Callable, Iterable

from .assessment_rule_registry import AssessmentParameter, AssessmentRuleRegistry, load_assessment_rule_registry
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


ROUTE_KEY_TELEMETRY_SCHEMA = "route_key_telemetry_v1"
MIN_SAMPLES_PER_SERIES = 3
SATELLITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
QueryRunner = Callable[[str], list[dict[str, Any]]]


class RouterKeyTelemetryError(RuntimeError):
    """Raised when router telemetry cannot be queried or interpreted safely."""


def _satellite_id(value: str) -> str:
    satellite = str(value)
    if not SATELLITE_ID_RE.fullmatch(satellite):
        raise RouterKeyTelemetryError("卫星标识只能包含字母、数字、点、下划线和连字符")
    return satellite


def _parse_time(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise RouterKeyTelemetryError(f"无法解析遥测时间: {value}") from exc
    else:
        raise RouterKeyTelemetryError(f"无法解析遥测时间: {value}")
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _request_window(start: str | datetime, end: str | datetime) -> tuple[datetime, datetime]:
    start_time, end_time = _parse_time(start), _parse_time(end)
    if start_time > end_time:
        raise RouterKeyTelemetryError("遥测查询起始时间不得晚于结束时间")
    return start_time, end_time


def _row_time(row: dict[str, Any]) -> datetime | None:
    value = row.get("onboard_time_utc")
    if value is None:
        return None
    try:
        return _parse_time(value)
    except RouterKeyTelemetryError:
        return None


def _row_value(row: dict[str, Any]) -> str | None:
    value = row.get("value")
    if value is None:
        return None
    token = str(value).strip()
    return token or None


def _item_status(
    *,
    raw_sample_count: int,
    normal_count: int,
    abnormal_count: int,
    unclassified_count: int,
    empty_value_count: int,
    invalid_time_count: int,
) -> tuple[str, str, str]:
    if raw_sample_count == 0:
        return "missing", "未评价", "ClickHouse 未返回该项目样本。"
    if normal_count + abnormal_count == 0:
        if empty_value_count == raw_sample_count and invalid_time_count == 0:
            return "missing", "未评价", "ClickHouse 仅返回空值，缺少可判读观测。"
        return "unreadable", "未评价", "样本无法按路由注册表判读。"
    if unclassified_count:
        if abnormal_count:
            return "uncertain", "需关注", "存在异常值及无法按路由注册表判读的样本。"
        return "uncertain", "未评价", "存在无法按路由注册表判读的样本。"
    if abnormal_count:
        return "evaluated", "需关注", ""
    return "evaluated", "正常", ""


def build_route_key_telemetry_query(
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
) -> str:
    """Build the bounded raw query for exactly the 22 registered router codes."""

    start_time, end_time = _request_window(start, end)
    try:
        safe_table = _identifier(table, "ClickHouse 数据表名")
    except RuntimeError as exc:
        raise RouterKeyTelemetryError(str(exc)) from exc
    safe_satellite = _satellite_id(satellite)
    parameters = load_assessment_rule_registry(safe_satellite).parameters("router")
    codes = ", ".join(_sql_literal(parameter.code) for parameter in parameters)
    return f"""
SELECT
  param_code,
  onboard_time_utc,
  value
FROM {safe_table}
WHERE id = {_sql_literal(safe_satellite)}
  AND param_code IN ({codes})
  AND onboard_time_utc >= {_time_sql(start_time)}
  AND onboard_time_utc <= {_time_sql(end_time)}
ORDER BY param_code, onboard_time_utc
""".strip()


def _resource_item(
    parameter: AssessmentParameter,
    rows: Iterable[dict[str, Any]],
    rule: object,
    *,
    database: str,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
) -> dict[str, Any]:
    entries = list(rows)
    raw_sample_count = len(entries)
    series: list[tuple[datetime, dict[str, Any]]] = []
    timestamps: list[datetime] = []
    normal_count = abnormal_count = unclassified_count = empty_value_count = 0
    invalid_time_count = 0
    for row in entries:
        timestamp, token = _row_time(row), _row_value(row)
        if timestamp is None:
            invalid_time_count += 1
            unclassified_count += 1
            continue
        timestamps.append(timestamp)
        if token is None:
            empty_value_count += 1
            continue
        try:
            numeric_value = float(token)
        except (TypeError, ValueError):
            numeric_value = None
        if numeric_value is not None and not isfinite(numeric_value):
            numeric_value = None
        state = rule.classify(numeric_value) if numeric_value is not None else None
        if state == "normal":
            normal_count += 1
        elif state == "abnormal":
            abnormal_count += 1
        else:
            unclassified_count += 1
        if numeric_value is not None:
            series.append(
                (timestamp, {"time": timestamp.isoformat() + "Z", "value": numeric_value, "state": state})
            )
    assessment_state, status, message = _item_status(
        raw_sample_count=raw_sample_count,
        normal_count=normal_count,
        abnormal_count=abnormal_count,
        unclassified_count=unclassified_count,
        empty_value_count=empty_value_count,
        invalid_time_count=invalid_time_count,
    )
    if invalid_time_count:
        message = "存在无法解析的 UTC 时间戳；该原始样本未参与资源状态或范围判读。"
    values = [sample["value"] for _, sample in series]
    return {
        "code": parameter.code,
        "name": parameter.name,
        "category": parameter.category,
        "raw_sample_count": raw_sample_count,
        "first_time": min(timestamps).isoformat() + "Z" if timestamps else None,
        "last_time": max(timestamps).isoformat() + "Z" if timestamps else None,
        "min_value": min(values) if values else None,
        "max_value": max(values) if values else None,
        "series": [sample for _, sample in sorted(series, key=lambda item: item[0])],
        "normal_count": normal_count,
        "abnormal_count": abnormal_count,
        "unclassified_count": unclassified_count,
        "empty_value_count": empty_value_count,
        "valid_sample_count": normal_count + abnormal_count,
        "assessment_state": assessment_state,
        "status": status,
        "message": message,
        "trace": {
            "database": database,
            "table": table,
            "satellite": satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
    }


def _discrete_item(
    parameter: AssessmentParameter,
    rows: Iterable[dict[str, Any]],
    rule: object,
    *,
    database: str,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
) -> dict[str, Any]:
    entries = list(rows)
    raw_sample_count = len(entries)
    value_counts: dict[str, int] = {}
    state_samples: list[tuple[datetime, dict[str, Any]]] = []
    timestamps: list[datetime] = []
    normal_count = abnormal_count = unclassified_count = empty_value_count = 0
    invalid_time_count = 0
    for row in entries:
        timestamp, token = _row_time(row), _row_value(row)
        if timestamp is None:
            invalid_time_count += 1
            unclassified_count += 1
            continue
        if token is None:
            empty_value_count += 1
            timestamps.append(timestamp)
            continue
        state = rule.classify(token) if token is not None else None
        if state == "normal":
            normal_count += 1
        elif state == "abnormal":
            abnormal_count += 1
        else:
            unclassified_count += 1
        if token is not None:
            value_counts[token] = value_counts.get(token, 0) + 1
        state_samples.append(
            (timestamp, {"time": timestamp.isoformat() + "Z", "value": token, "state": state})
        )
        timestamps.append(timestamp)
    assessment_state, status, message = _item_status(
        raw_sample_count=raw_sample_count,
        normal_count=normal_count,
        abnormal_count=abnormal_count,
        unclassified_count=unclassified_count,
        empty_value_count=empty_value_count,
        invalid_time_count=invalid_time_count,
    )
    if invalid_time_count:
        message = "存在无法解析的 UTC 时间戳；该原始样本未参与状态判读或矩阵。"
    return {
        "code": parameter.code,
        "name": parameter.name,
        "category": parameter.category,
        "raw_sample_count": raw_sample_count,
        "first_time": min(timestamps).isoformat() + "Z" if timestamps else None,
        "last_time": max(timestamps).isoformat() + "Z" if timestamps else None,
        "value_counts": [
            {"value": value, "sample_count": value_counts[value]}
            for value in sorted(value_counts)
        ],
        "state_samples": [sample for _, sample in sorted(state_samples, key=lambda item: item[0])],
        "normal_count": normal_count,
        "abnormal_count": abnormal_count,
        "unclassified_count": unclassified_count,
        "empty_value_count": empty_value_count,
        "valid_sample_count": normal_count + abnormal_count,
        "assessment_state": assessment_state,
        "status": status,
        "message": message,
        "trace": {
            "database": database,
            "table": table,
            "satellite": satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
    }


def _slot_columns(start: datetime, end: datetime) -> tuple[str, list[str]]:
    if end - start > timedelta(hours=48):
        columns: list[str] = []
        cursor = datetime.combine(start.date(), datetime.min.time())
        final = datetime.combine(end.date(), datetime.min.time())
        while cursor <= final:
            columns.append(cursor.date().isoformat())
            cursor += timedelta(days=1)
        return "day", columns
    cursor = start.replace(minute=0, second=0, microsecond=0)
    final = end.replace(minute=0, second=0, microsecond=0)
    columns = []
    while cursor <= final:
        columns.append(cursor.strftime("%Y-%m-%dT%H:00Z"))
        cursor += timedelta(hours=1)
    return "hour", columns


def _slot_for(timestamp: datetime, granularity: str) -> str:
    if granularity == "day":
        return timestamp.date().isoformat()
    return timestamp.strftime("%Y-%m-%dT%H:00Z")


def _state_matrix(items: Iterable[dict[str, Any]], start: datetime, end: datetime) -> dict[str, Any]:
    granularity, columns = _slot_columns(start, end)
    rows: dict[str, dict[str, str | None]] = {}
    for item in items:
        if "state_samples" not in item:
            continue
        cells: dict[str, str | None] = {column: None for column in columns}
        for sample in item["state_samples"]:
            if not isinstance(sample, dict) or sample.get("state") not in {"normal", "abnormal"}:
                continue
            timestamp = _row_time({"onboard_time_utc": sample.get("time")})
            if timestamp is None:
                continue
            slot = _slot_for(timestamp, granularity)
            if slot not in cells:
                continue
            if sample["state"] == "abnormal" or cells[slot] is None:
                cells[slot] = sample["state"]
        rows[str(item["code"])] = cells
    return {"granularity": granularity, "columns": columns, "rows": rows}


def aggregate_route_key_telemetry(
    query_runner: QueryRunner,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    database: str,
    table: str,
    *,
    registry: AssessmentRuleRegistry | None = None,
) -> dict[str, Any]:
    """Aggregate real raw rows into the deterministic route telemetry contract."""

    safe_satellite = _satellite_id(satellite)
    start_time, end_time = _request_window(start, end)
    registry = registry or load_assessment_rule_registry(safe_satellite)
    if registry.satellite != safe_satellite:
        raise RouterKeyTelemetryError("路由判据注册表卫星与查询卫星不一致")
    parameters = tuple(registry.parameters("router"))
    rows = query_runner(build_route_key_telemetry_query(table, safe_satellite, start_time, end_time))
    by_code: dict[str, list[dict[str, Any]]] = {parameter.code: [] for parameter in parameters}
    for row in rows or []:
        if isinstance(row, dict) and str(row.get("param_code")) in by_code:
            by_code[str(row["param_code"])].append(row)
    items: list[dict[str, Any]] = []
    for parameter in parameters:
        rule = registry.rule_for(parameter.code, scope="router")
        if rule is None:
            raise RouterKeyTelemetryError(f"路由参数 {parameter.code} 缺少权威判据")
        kwargs = {
            "database": str(database),
            "table": str(table),
            "satellite": safe_satellite,
            "start": start,
            "end": end,
        }
        if parameter.category == "系统资源":
            items.append(_resource_item(parameter, by_code[parameter.code], rule, **kwargs))
        else:
            items.append(_discrete_item(parameter, by_code[parameter.code], rule, **kwargs))
    return {
        "schema_version": ROUTE_KEY_TELEMETRY_SCHEMA,
        "source": {"kind": "clickhouse", "database": str(database), "table": str(table)},
        "request": {
            "satellite": safe_satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
        "summary": {
            "expected_count": len(items),
            "found_count": sum(1 for item in items if item["raw_sample_count"] > 0),
            "raw_returned_count": sum(1 for item in items if item["raw_sample_count"] > 0),
            "readable_count": sum(1 for item in items if item["valid_sample_count"] > 0),
            "evaluable_count": sum(
                1
                for item in items
                if item["assessment_state"] == "evaluated"
                and item["valid_sample_count"] >= MIN_SAMPLES_PER_SERIES
            ),
            "missing_codes": [item["code"] for item in items if item["raw_sample_count"] == 0],
            "empty_value_codes": [
                item["code"]
                for item in items
                if item["raw_sample_count"] > 0 and item["assessment_state"] == "missing"
            ],
            "unreadable_codes": [
                item["code"]
                for item in items
                if item["raw_sample_count"] > 0 and item["assessment_state"] == "unreadable"
            ],
        },
        "items": items,
        "matrix": _state_matrix(items, start_time, end_time),
    }


def _route_quality_gate(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the route-only minimum-sample gate for already aggregated items."""

    covered = [
        item
        for item in items
        if item.get("assessment_state") == "evaluated"
        and int(item.get("valid_sample_count") or 0) >= MIN_SAMPLES_PER_SERIES
    ]
    below_threshold = [
        str(item["code"])
        for item in items
        if int(item.get("raw_sample_count") or 0) > 0
        and 0 < int(item.get("valid_sample_count") or 0) < MIN_SAMPLES_PER_SERIES
    ]
    reasons = []
    if below_threshold:
        reasons.append(
            f"以下序列有效样本数不足 {MIN_SAMPLES_PER_SERIES} 条：{', '.join(below_threshold)}"
        )
    return {
        "passed": not reasons,
        "critical_metric_count": len(items),
        "covered_critical_metric_count": len(covered),
        "key_metric_coverage": round(len(covered) / len(items) * 100, 1) if items else 0.0,
        "minimum_samples_per_series": MIN_SAMPLES_PER_SERIES,
        "reasons": reasons,
    }


def _metric_from_route_item(item: dict[str, Any]) -> TelemetryMetric:
    value_counts = {
        str(entry["value"]): int(entry["sample_count"])
        for entry in item.get("value_counts", [])
        if isinstance(entry, dict) and "value" in entry and "sample_count" in entry
    }
    samples = item.get("state_samples") or item.get("series") or []
    return TelemetryMetric(
        name=str(item["name"]),
        code=str(item["code"]),
        category=str(item.get("category") or "星载路由"),
        value_counts=value_counts,
        samples=[dict(sample) for sample in samples if isinstance(sample, dict)],
        source_path="clickhouse:route_key_telemetry",
    )


def _assessment_from_route_item(
    item: dict[str, Any], metric: TelemetryMetric, satellite: str
) -> MetricAssessment:
    valid_sample_count = int(item.get("valid_sample_count") or 0)
    normal_count = int(item.get("normal_count") or 0)
    abnormal_count = int(item.get("abnormal_count") or 0)
    state = str(item.get("assessment_state") or "missing")
    normal_ratio = (
        round(normal_count / valid_sample_count * 100, 1)
        if state == "evaluated" and valid_sample_count > 0
        else None
    )
    severity = None
    if state == "evaluated" and abnormal_count:
        if normal_ratio is not None and normal_ratio >= 95:
            severity = "低"
        elif normal_ratio is not None and normal_ratio >= 75:
            severity = "中"
        else:
            severity = "高"
    return MetricAssessment(
        metric=metric,
        status=str(item.get("status") or "未评价"),
        assessment_state=state,
        sample_count=valid_sample_count,
        normal_count=normal_count,
        abnormal_count=abnormal_count,
        normal_ratio=normal_ratio,
        rule_source=f"registry:{satellite}/router",
        unclassified_count=int(item.get("unclassified_count") or 0),
        severity=severity,
        message=str(item.get("message") or ""),
    )


def assessments_from_route_key_telemetry(
    payload: dict[str, Any],
) -> tuple[list[TelemetryMetric], list[MetricAssessment], dict[str, object]]:
    """Convert route-only ClickHouse evidence into report assessments and health."""

    if payload.get("schema_version") != ROUTE_KEY_TELEMETRY_SCHEMA:
        raise RouterKeyTelemetryError("路由关键遥测输入 schema 不匹配")
    request = payload.get("request")
    satellite = request.get("satellite") if isinstance(request, dict) else None
    if not isinstance(satellite, str) or not satellite:
        raise RouterKeyTelemetryError("路由关键遥测输入缺少卫星 ID")
    items = payload.get("items")
    expected_count = len(load_assessment_rule_registry(satellite).parameters("router"))
    if not isinstance(items, list) or len(items) != expected_count:
        raise RouterKeyTelemetryError(f"路由关键遥测输入必须覆盖注册表声明的 {expected_count} 项")
    if any(not isinstance(item, dict) or not item.get("code") or not item.get("name") for item in items):
        raise RouterKeyTelemetryError("路由关键遥测项缺少名称或代号")

    metrics = [_metric_from_route_item(item) for item in items]
    assessments = [
        _assessment_from_route_item(item, metric, satellite)
        for item, metric in zip(items, metrics, strict=True)
    ]
    quality_gate = _route_quality_gate(items)
    evaluated = [
        assessment
        for assessment in assessments
        if assessment.assessment_state == "evaluated"
        and assessment.sample_count >= MIN_SAMPLES_PER_SERIES
    ]
    coverage_ratio = float(quality_gate["key_metric_coverage"])
    if not quality_gate["passed"] or not evaluated:
        return metrics, assessments, {
            "score": None,
            "coverage_ratio": coverage_ratio,
            "confidence": "未评价",
            "risk_level": "数据不足",
            "quality_gate": quality_gate,
        }
    score = round(sum(item.normal_ratio or 0.0 for item in evaluated) / len(evaluated), 1)
    return metrics, assessments, {
        "score": score,
        "coverage_ratio": coverage_ratio,
        "confidence": confidence_from_coverage(score, coverage_ratio),
        "risk_level": "低" if score >= 70 else "中" if score >= 50 else "高",
        "quality_gate": quality_gate,
    }


def query_route_key_telemetry(
    output_path: str | Path,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    *,
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict[str, Any]:
    """Run the established ClickHouse client path once and save the JSON evidence."""

    connection, table = _load_connection(config_path)
    client = None
    try:
        client, query_runner = _query_runner(connection)
        payload = aggregate_route_key_telemetry(
            query_runner,
            satellite,
            start,
            end,
            str(connection["database"]),
            table or DEFAULT_TABLE,
        )
    finally:
        if client is not None:
            client.close()
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
