"""ClickHouse-backed key telemetry summary for the thermal status report."""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

import yaml

from .assessment_rule_registry import (
    AssessmentParameter,
    AssessmentRuleRegistry,
    load_assessment_rule_registry,
)
from .evaluator import calculate_health
from .models import MetricAssessment, TelemetryMetric


THERMAL_KEY_TELEMETRY_SCHEMA = "thermal_key_telemetry_v1"
DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "dev-santi" / "configs_q00_status_check.yaml"
DEFAULT_TABLE = "telemetry_raw"
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
QueryRunner = Callable[[str], list[dict[str, Any]]]


class ThermalKeyTelemetryError(RuntimeError):
    """Raised when thermal key telemetry cannot be aggregated safely."""


def _sql_literal(value: str) -> str:
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _identifier(value: str, label: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise ThermalKeyTelemetryError(f"{label} 只能包含字母、数字和下划线")
    return value


def _time_sql(value: str | datetime) -> str:
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ThermalKeyTelemetryError(f"无法解析 ClickHouse 查询时间: {value}") from exc
    return "toDateTime64(" + _sql_literal(parsed.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]) + ", 3)"


def _load_connection(config_path: str | Path) -> tuple[dict[str, Any], str]:
    try:
        config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise ThermalKeyTelemetryError(f"无法读取 ClickHouse 配置: {config_path}") from exc
    if not isinstance(config, dict):
        raise ThermalKeyTelemetryError("ClickHouse 配置顶层必须是对象")
    connection = dict(config.get("clickhouse") or {})
    env_map = {
        "host": "TAIYI_CH_HOST",
        "http_port": "TAIYI_CH_HTTP_PORT",
        "username": "TAIYI_CH_USERNAME",
        "password": "TAIYI_CH_PASSWORD",
        "database": "TAIYI_CH_DATABASE",
        "table": "TAIYI_CH_TABLE",
    }
    for key, env_name in env_map.items():
        if os.environ.get(env_name):
            connection[key] = os.environ[env_name]
    missing = [
        key
        for key in ("host", "http_port", "username", "password", "database")
        if connection.get(key) in (None, "")
    ]
    if missing:
        raise ThermalKeyTelemetryError("缺少 ClickHouse 连接配置: " + ", ".join(missing))
    try:
        connection["http_port"] = int(connection["http_port"])
    except (TypeError, ValueError) as exc:
        raise ThermalKeyTelemetryError("ClickHouse http_port 必须为整数") from exc
    table = str(os.environ.get("TAIYI_CH_TABLE") or connection.get("long_table") or connection.get("table") or DEFAULT_TABLE)
    return connection, _identifier(table, "ClickHouse 数据表名")


def _query_runner(connection: dict[str, Any]) -> tuple[Any, QueryRunner]:
    try:
        import clickhouse_connect
    except ImportError as exc:
        raise ThermalKeyTelemetryError("缺少 clickhouse-connect；请使用太乙工作区环境运行") from exc
    client = clickhouse_connect.get_client(
        host=str(connection["host"]),
        port=int(connection["http_port"]),
        username=str(connection["username"]),
        password=str(connection["password"]),
        database=str(connection["database"]),
    )

    def query(sql: str) -> list[dict[str, Any]]:
        try:
            result = client.query(sql)
        except Exception as exc:
            raise ThermalKeyTelemetryError(f"ClickHouse 热控关键遥测聚合失败: {type(exc).__name__}") from exc
        return [dict(zip(result.column_names, row)) for row in result.result_rows]

    return client, query


def build_thermal_key_summary_query(
    *,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    parameters: Iterable[AssessmentParameter] | None = None,
) -> str:
    """Build one aggregate query for all registry-declared thermal parameters."""
    parameters = tuple(parameters or load_assessment_rule_registry(satellite).parameters("thermal"))
    codes = ", ".join(_sql_literal(parameter.code) for parameter in parameters)
    normal_terms = " OR ".join(
        "(" + " AND ".join(
            (
                f"param_code = {_sql_literal(parameter.code)}",
                "valid_numeric_value",
                f"numeric_value >= {float(parameter.minimum):g}",
                f"numeric_value <= {float(parameter.maximum):g}",
            )
        ) + ")"
        for parameter in parameters
    )
    return f"""
WITH
  toFloat64OrNull(toString(value)) AS numeric_value,
  numeric_value IS NOT NULL AND isFinite(numeric_value) AS valid_numeric_value
SELECT
  param_code AS code,
  countIf(valid_numeric_value) AS valid_sample_count,
  countIf({normal_terms}) AS normal_count,
  minOrNullIf(numeric_value, valid_numeric_value) AS min_value,
  maxOrNullIf(numeric_value, valid_numeric_value) AS max_value
FROM {_identifier(table, 'ClickHouse 数据表名')}
WHERE id = {_sql_literal(satellite)}
  AND param_code IN ({codes})
  AND onboard_time_utc >= {_time_sql(start)}
  AND onboard_time_utc <= {_time_sql(end)}
GROUP BY param_code
ORDER BY param_code
""".strip()


def build_thermal_heater_state_query(
    *,
    table: str,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    heater_codes: Iterable[str],
) -> str:
    """Build one wide-table aggregate for primary-heater autonomy and switch states."""

    codes = tuple(sorted(set(heater_codes)))
    if not codes:
        raise ThermalKeyTelemetryError("热控主加热器关联不能为空")
    state_columns = ",\n        ".join(
        f"({_sql_literal(code)}, toString({_identifier(code, '主加热器状态代号')}))"
        for code in codes
    )
    return f"""
WITH
  arrayJoin([
        {state_columns}
  ]) AS heater_pair,
  tupleElement(heater_pair, 1) AS heater_code,
  tupleElement(heater_pair, 2) AS raw_state,
  toUInt8OrNull(multiIf(
    startsWith(heater_code, 'TMU109_') AND raw_state IN ('0', '禁'), '0',
    startsWith(heater_code, 'TMU109_') AND raw_state IN ('1', '准'), '1',
    startsWith(heater_code, 'TMU110_') AND raw_state IN ('0', '关'), '0',
    startsWith(heater_code, 'TMU110_') AND raw_state IN ('1', '开'), '1',
    NULL
  )) AS state
SELECT
  heater_code,
  countIf(state IN (0, 1)) AS valid_sample_count,
  argMaxIf(state, onboard_time_utc, state IN (0, 1)) AS latest_state,
  countIf(state = 1) AS on_sample_count,
  countIf(state = 0) AS off_sample_count
FROM {_identifier(table, 'ClickHouse 数据表名')}
WHERE onboard_time_utc >= {_time_sql(start)}
  AND onboard_time_utc <= {_time_sql(end)}
GROUP BY heater_code
ORDER BY heater_code
""".strip()


def _nonnegative_int(value: object) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return 0
    return max(result, 0)


def _valid_binary(value: object) -> int | None:
    try:
        state = int(value)
    except (TypeError, ValueError):
        return None
    return state if state in (0, 1) else None


def aggregate_thermal_key_telemetry(
    *,
    query_runner: QueryRunner,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    database: str,
    table: str,
    heater_state_table: str | None = None,
    registry: AssessmentRuleRegistry | None = None,
) -> dict[str, Any]:
    """Evaluate the 16 registry parameters from one ClickHouse aggregate result."""
    registry = registry or load_assessment_rule_registry(satellite)
    parameters = registry.parameters("thermal")
    heater_state_table = heater_state_table or table
    rows = query_runner(
        build_thermal_key_summary_query(
            table=table,
            satellite=satellite,
            start=start,
            end=end,
            parameters=parameters,
        )
    )
    by_code = {str(row.get("code")): row for row in rows if row.get("code")}
    heater_codes = {
        heater_code
        for parameter in parameters
        for heater_code in (
            registry.heater_link_for(parameter.code).autonomy_code,
            registry.heater_link_for(parameter.code).switch_code,
        )
    }
    heater_rows = query_runner(
        build_thermal_heater_state_query(
            table=heater_state_table,
            satellite=satellite,
            start=start,
            end=end,
            heater_codes=heater_codes,
        )
    )
    heater_by_code = {
        str(row.get("heater_code")): row
        for row in heater_rows
        if row.get("heater_code")
    }
    items = []
    for parameter in parameters:
        row = by_code.get(parameter.code)
        valid = int(row.get("valid_sample_count") or 0) if row else 0
        normal = int(row.get("normal_count") or 0) if row else 0
        normal = min(max(normal, 0), valid)
        abnormal = valid - normal
        available = valid > 0
        min_val = row.get("min_value") if row else None
        max_val = row.get("max_value") if row else None
        try:
            min_val = float(min_val) if min_val is not None else None
        except (TypeError, ValueError):
            min_val = None
        if min_val is not None and not math.isfinite(min_val):
            min_val = None
        try:
            max_val = float(max_val) if max_val is not None else None
        except (TypeError, ValueError):
            max_val = None
        if max_val is not None and not math.isfinite(max_val):
            max_val = None
        ratio = round(normal / valid * 100, 1) if available else None
        if not available:
            state, status = "missing", "未评价"
        elif abnormal == 0:
            state, status = "evaluated", "正常"
        elif ratio >= 95:
            state, status = "evaluated", "提示"
        elif ratio >= 75:
            state, status = "evaluated", "需关注"
        else:
            state, status = "evaluated", "需排查"
        heater_link = registry.heater_link_for(parameter.code)
        autonomy_row = heater_by_code.get(heater_link.autonomy_code)
        autonomy_valid = _nonnegative_int(
            autonomy_row.get("valid_sample_count") if autonomy_row else 0
        )
        autonomy_value = _valid_binary(
            autonomy_row.get("latest_state") if autonomy_row else None
        )
        autonomy_state = (
            {0: "禁", 1: "准"}.get(autonomy_value)
            if autonomy_valid and autonomy_value is not None
            else None
        )
        switch_row = heater_by_code.get(heater_link.switch_code)
        on_count = _nonnegative_int(
            switch_row.get("on_sample_count") if switch_row else 0
        )
        off_count = _nonnegative_int(
            switch_row.get("off_sample_count") if switch_row else 0
        )
        switch_total = on_count + off_count
        heater_duty_cycle = (
            round(on_count / switch_total * 100, 1) if switch_total else None
        )
        items.append(
            {
                "name": parameter.name,
                "code": parameter.code,
                "category": parameter.category,
                "minimum": float(parameter.minimum),
                "maximum": float(parameter.maximum),
                "available": available,
                "valid_sample_count": valid if available else None,
                "normal_count": normal if available else None,
                "abnormal_count": abnormal if available else None,
                "normal_ratio": ratio,
                "min_value": min_val if available else None,
                "max_value": max_val if available else None,
                "autonomy_state": autonomy_state,
                "heater_on_sample_count": on_count if switch_total else None,
                "heater_off_sample_count": off_count if switch_total else None,
                "heater_duty_cycle": heater_duty_cycle,
                "assessment_state": state,
                "status": status,
                "trace": {
                    "database": database,
                    "table": table,
                    "satellite": satellite,
                    "requested_time_range": {"start_time": str(start), "end_time": str(end)},
                },
            }
        )
    found = [item for item in items if item["available"]]
    return {
        "schema_version": THERMAL_KEY_TELEMETRY_SCHEMA,
        "source": {"kind": "clickhouse", "database": database, "table": table},
        "request": {
            "satellite": satellite,
            "requested_time_range": {"start_time": str(start), "end_time": str(end)},
        },
        "summary": {
            "expected_count": len(items),
            "found_count": len(found),
            "missing_codes": [item["code"] for item in items if not item["available"]],
        },
        "items": items,
    }


def query_thermal_key_telemetry(
    *,
    output_path: str | Path,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict[str, Any]:
    """Query ClickHouse once and persist the report-only thermal key summary."""
    connection, table = _load_connection(config_path)
    heater_state_table = str(
        connection.get("wide_table") or connection.get("table") or table
    )
    client = None
    try:
        client, query_runner = _query_runner(connection)
        payload = aggregate_thermal_key_telemetry(
            query_runner=query_runner,
            satellite=satellite,
            start=start,
            end=end,
            database=str(connection["database"]),
            table=table,
            heater_state_table=heater_state_table,
        )
    finally:
        if client is not None:
            client.close()
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def assessments_from_thermal_key_telemetry(
    payload: dict[str, Any],
) -> tuple[list[TelemetryMetric], list[MetricAssessment], dict[str, object]]:
    """Convert the ClickHouse summary into the report model's only key assessments."""
    if payload.get("schema_version") != THERMAL_KEY_TELEMETRY_SCHEMA:
        raise ThermalKeyTelemetryError("热控关键遥测输入 schema 不匹配")
    items = payload.get("items")
    request = payload.get("request", {})
    satellite = request.get("satellite") if isinstance(request, dict) else None
    if not isinstance(satellite, str) or not satellite:
        raise ThermalKeyTelemetryError("热控关键遥测输入缺少卫星 ID")
    expected_count = len(load_assessment_rule_registry(satellite).parameters("thermal"))
    if not isinstance(items, list) or len(items) != expected_count:
        raise ThermalKeyTelemetryError(f"热控关键遥测输入必须覆盖注册表声明的 {expected_count} 项")
    metrics: list[TelemetryMetric] = []
    assessments: list[MetricAssessment] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("code") or not item.get("name"):
            raise ThermalKeyTelemetryError("热控关键遥测项缺少名称或代号")
        metric = TelemetryMetric(
            name=str(item["name"]),
            code=str(item["code"]),
            category=str(item.get("category") or "热控"),
            source_path="clickhouse:thermal_key_telemetry",
        )
        metric.min_value = item.get("min_value")
        metric.max_value = item.get("max_value")
        available = bool(item.get("available"))
        assessments.append(
            MetricAssessment(
                metric=metric,
                status=str(item.get("status") or "未评价"),
                assessment_state=str(item.get("assessment_state") or "missing"),
                sample_count=int(item.get("valid_sample_count") or 0),
                normal_count=int(item.get("normal_count") or 0),
                abnormal_count=int(item.get("abnormal_count") or 0),
                normal_ratio=float(item["normal_ratio"]) if available and item.get("normal_ratio") is not None else None,
                rule_source=f"registry:{satellite}/thermal" if available else None,
                message="" if available else "ClickHouse 未返回可判读数值。",
            )
        )
        metrics.append(metric)
    return metrics, assessments, calculate_health(assessments)
