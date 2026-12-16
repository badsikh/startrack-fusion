"""Compact ClickHouse handoff for the 44 whole-spacecraft key parameters.

The report model receives aggregates only.  Full telemetry series and
ClickHouse credentials deliberately never enter the generated JSON.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable

from .assessment_rule_registry import (
    DiscreteRule,
    DisplayMapping,
    load_assessment_rule_registry,
)


SPACECRAFT_KEY_PARAMETERS_SCHEMA = "spacecraft_key_parameters_v1"
DEFAULT_TABLE = "telemetry_raw"
IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# The status-check YAML uses the TMU codes, while the raw ClickHouse table
# currently stores these two physical measurements under TMH codes.
CODE_ALIASES: dict[str, tuple[str, ...]] = {
    "TMU143": ("TMH023",),
    "TMU145": ("TMH024",),
}

# These parameters are decoded from shared raw words.  Mixed value/value_str
# decoding for the same raw word has been observed in production; automatic
# fault confirmation is therefore suspended when that condition is present.
SHARED_RAW_DECODE_GROUPS: tuple[tuple[str, ...], ...] = (
    ("TMU106_b0", "TMU106_b1"),
    ("TMK4314", "TMK4315", "TMK4316", "TMK4317"),
)

QueryRunner = Callable[[str], list[dict[str, Any]]]


class KeyParameterQueryError(RuntimeError):
    """Raised when the request or ClickHouse aggregate cannot be trusted."""


def catalog_entries(satellite: str = "SCS-01-01") -> list[dict[str, str]]:
    """Return the fixed whole-spacecraft catalog from Taiyi's registry."""

    registry = load_assessment_rule_registry(satellite)
    return [
        {
            "catalog_system": parameter.system or "",
            "code": parameter.code,
            "catalog_name": parameter.name,
        }
        for parameter in registry.parameters("whole_spacecraft")
    ]


def _sql_literal(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _identifier(value: str, label: str) -> str:
    if not IDENTIFIER_RE.fullmatch(value):
        raise KeyParameterQueryError(f"{label}只能包含字母、数字和下划线: {value!r}")
    return value


def _parse_time(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError as exc:
        raise KeyParameterQueryError(f"无法解析 ISO-8601 时间: {value}") from exc


def _time_sql(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _json_time(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return str(value)


def _json_number(value: Any) -> float | int | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return int(number) if number.is_integer() else number


def _canonical_value(value: Any) -> str | None:
    number = _json_number(value)
    if number is None:
        return None
    return str(number)


def _candidate_clause(entries: Iterable[dict[str, str]]) -> str:
    entries = list(entries)
    codes = {
        source_code
        for entry in entries
        for source_code in (entry["code"], *CODE_ALIASES.get(entry["code"], ()))
    }
    names = {entry["catalog_name"] for entry in entries}
    code_sql = ", ".join(_sql_literal(value) for value in sorted(codes))
    name_sql = ", ".join(_sql_literal(value) for value in sorted(names))
    return f"(param_code IN ({code_sql}) OR param_name IN ({name_sql}))"


def build_summary_query(
    *, table: str, satellite: str, start: datetime, end: datetime
) -> str:
    table = _identifier(table, "数据表名")
    candidates = _candidate_clause(catalog_entries(satellite))
    return f"""/* spacecraft_key_parameters:summary */
SELECT
  param_code AS source_code,
  argMax(param_name, onboard_time_utc) AS source_name,
  argMax(system_name, onboard_time_utc) AS source_system,
  count() AS sample_count,
  countIf(value IS NOT NULL) AS numeric_count,
  countIf(notEmpty(value_str)) AS categorical_count,
  min(value) AS minimum,
  max(value) AS maximum,
  avg(value) AS average,
  min(onboard_time_utc) AS first_time,
  max(onboard_time_utc) AS latest_time,
  argMin(raw_value, onboard_time_utc) AS first_raw_value,
  argMax(raw_value, onboard_time_utc) AS latest_raw_value,
  argMin(ifNull(value, CAST('NaN', 'Float64')), onboard_time_utc) AS first_numeric_value,
  argMax(ifNull(value, CAST('NaN', 'Float64')), onboard_time_utc) AS latest_numeric_value,
  argMin(value_str, onboard_time_utc) AS first_value_str,
  argMax(value_str, onboard_time_utc) AS latest_value_str,
  countIf(status != 0) AS nonzero_source_status_count
FROM {table}
WHERE id = {_sql_literal(satellite)}
  AND onboard_time_utc >= toDateTime64({_sql_literal(_time_sql(start))}, 3)
  AND onboard_time_utc <= toDateTime64({_sql_literal(_time_sql(end))}, 3)
  AND {candidates}
GROUP BY param_code
ORDER BY param_code
"""


def build_distribution_query(
    *, table: str, satellite: str, start: datetime, end: datetime, entries: Iterable[dict[str, str]]
) -> str:
    table = _identifier(table, "数据表名")
    candidates = _candidate_clause(entries)
    return f"""/* spacecraft_key_parameters:distribution */
SELECT
  param_code AS source_code,
  raw_value,
  value AS numeric_value,
  value_str,
  count() AS sample_count
FROM {table}
WHERE id = {_sql_literal(satellite)}
  AND onboard_time_utc >= toDateTime64({_sql_literal(_time_sql(start))}, 3)
  AND onboard_time_utc <= toDateTime64({_sql_literal(_time_sql(end))}, 3)
  AND {candidates}
GROUP BY param_code, raw_value, value, value_str
ORDER BY param_code, sample_count DESC
"""


def _choose_summary(
    entry: dict[str, str], summaries: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, str]:
    def largest(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        return max(rows, key=lambda row: int(row.get("sample_count") or 0), default=None)

    exact = largest([row for row in summaries if str(row.get("source_code")) == entry["code"]])
    if exact:
        return exact, "code"
    aliases = set(CODE_ALIASES.get(entry["code"], ()))
    alias = largest([row for row in summaries if str(row.get("source_code")) in aliases])
    if alias:
        return alias, "code_alias"
    by_name = largest(
        [row for row in summaries if str(row.get("source_name")) == entry["catalog_name"]]
    )
    return (by_name, "name_fallback") if by_name else (None, "missing")


def _assessment_status(normal: int, abnormal: int) -> tuple[str, float | None]:
    evaluated = normal + abnormal
    if evaluated == 0:
        return "未评价", None
    ratio = round(normal / evaluated * 100, 1)
    if abnormal == 0:
        return "正常", ratio
    return ("建议关注" if ratio >= 75 else "需排查"), ratio


def _valid_observed_label(value: Any) -> str | None:
    if value is None:
        return None
    label = str(value).strip()
    if not label or re.search(r"\b(?:nan|inf(?:inity)?)\b", label, re.IGNORECASE):
        return None
    try:
        if not math.isfinite(float(label)):
            return None
    except ValueError:
        pass
    return label


def _observed_value(row: dict[str, Any]) -> tuple[str | None, str | None]:
    value_str = _valid_observed_label(row.get("value_str"))
    if value_str:
        return value_str, "value_str"
    raw_value = _valid_observed_label(row.get("raw_value"))
    if raw_value:
        return raw_value, "raw_value"
    value = _canonical_value(row.get("numeric_value"))
    return value, "value" if value is not None else None


def _observed_value_counts(rows: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        count = int(row.get("sample_count") or 0)
        value, _ = _observed_value(row)
        if count > 0 and value is not None:
            counts[value] += count
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def _observed_sources(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(
        {
            source
            for row in rows
            if int(row.get("sample_count") or 0) > 0
            for _, source in [_observed_value(row)]
            if source is not None
        }
    )


def _mapped_observation(
    row: dict[str, Any], mapping: DisplayMapping
) -> tuple[str | None, str | None]:
    value_str = _valid_observed_label(row.get("value_str"))
    if value_str in mapping.values.values():
        return value_str, "value_str"
    numeric_value = _canonical_value(row.get("numeric_value"))
    if numeric_value is not None:
        label = mapping.label_for(numeric_value)
        if label is not None:
            return label, "value"
    raw_value = _valid_observed_label(row.get("raw_value"))
    if raw_value is not None:
        label = mapping.label_for(raw_value)
        if label is not None:
            return label, "raw_value"
    return None, None


def _evaluate_distribution(
    *,
    code: str,
    rows: list[dict[str, Any]],
    rule: DiscreteRule | None,
    mapping: DisplayMapping | None = None,
) -> dict[str, Any]:
    if mapping is not None:
        normal = abnormal = unclassified = 0
        decoded_sources: set[str] = set()
        decoded_counts: dict[str, int] = defaultdict(int)
        observed_counts: dict[str, int] = defaultdict(int)
        direct_mapping = set(mapping.values.values()) == {"正常", "异常"}
        for row in rows:
            count = int(row.get("sample_count") or 0)
            if count <= 0:
                continue
            label, source = _mapped_observation(row, mapping)
            if label is None:
                unclassified += count
                continue
            decoded_sources.add(source or "")
            decoded_counts[label] += count
            observed_counts[label] += count
            classification = (
                rule.classify(label)
                if rule is not None
                else mapping.classify_label(label)
            )
            if classification == "normal":
                normal += count
            elif classification == "abnormal":
                abnormal += count
            elif rule is not None or direct_mapping:
                unclassified += count

        observed_value_counts = dict(
            sorted(observed_counts.items(), key=lambda item: (-item[1], item[0]))
        )
        decoded_value_counts = dict(
            sorted(decoded_counts.items(), key=lambda item: (-item[1], item[0]))[:10]
        )
        if not unclassified and observed_value_counts and rule is None and not direct_mapping:
            normal = sum(observed_value_counts.values())
            return {
                "normal_count": normal,
                "abnormal_count": 0,
                "unclassified_count": 0,
                "normal_ratio": 100.0,
                "status": "正常",
                "assessment_state": "provisional_normal",
                "decoded_sources": sorted(decoded_sources),
                "decoded_value_counts": decoded_value_counts,
                "observed_value_counts": observed_value_counts,
            }

        status, ratio = _assessment_status(normal, abnormal)
        state = "evaluated" if ratio is not None and unclassified == 0 else "decode_unverified"
        if state != "evaluated":
            status, ratio = "未评价", None
        return {
            "normal_count": normal if state == "evaluated" else 0,
            "abnormal_count": abnormal if state == "evaluated" else 0,
            "unclassified_count": unclassified if state == "evaluated" else (
                unclassified + normal + abnormal
            ),
            "normal_ratio": ratio,
            "status": status,
            "assessment_state": state,
            "decoded_sources": sorted(decoded_sources),
            "decoded_value_counts": decoded_value_counts,
            "observed_value_counts": observed_value_counts,
            "provisional_classification": (
                {"normal_count": normal, "abnormal_count": abnormal}
                if state != "evaluated" and normal + abnormal
                else None
            ),
        }

    observed_value_counts = _observed_value_counts(rows)
    observed_sources = _observed_sources(rows)
    if rule is None:
        observed_count = sum(observed_value_counts.values())
        if observed_count:
            return {
                "normal_count": observed_count,
                "abnormal_count": 0,
                "unclassified_count": sum(int(row.get("sample_count") or 0) for row in rows)
                - observed_count,
                "normal_ratio": 100.0,
                "status": "正常",
                "assessment_state": "provisional_normal",
                "decoded_sources": observed_sources,
                "decoded_value_counts": {},
                "observed_value_counts": observed_value_counts,
            }
        return {
            "normal_count": 0,
            "abnormal_count": 0,
            "unclassified_count": sum(int(row.get("sample_count") or 0) for row in rows),
            "normal_ratio": None,
            "status": "未评价",
            "assessment_state": "no_rule",
            "decoded_sources": observed_sources,
            "decoded_value_counts": {},
            "observed_value_counts": observed_value_counts,
        }

    normal = abnormal = unclassified = 0
    decoded_sources: set[str] = set()
    decoded_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        count = int(row.get("sample_count") or 0)
        if rule.value_domain == "raw":
            token = _canonical_value(row.get("numeric_value"))
            source = "value"
            if token is None and row.get("value_str") not in (None, ""):
                source = "value_str"
        else:
            token = str(row.get("value_str") or "") or None
            source = "value_str"
        if token is not None or row.get("value_str") not in (None, ""):
            decoded_sources.add(source)
        if token is None:
            unclassified += count
            continue
        decoded_counts[token] += count
        classification = rule.classify(token)
        if classification == "normal":
            normal += count
        elif classification == "abnormal":
            abnormal += count
        else:
            unclassified += count
    status, ratio = _assessment_status(normal, abnormal)
    state = "evaluated" if ratio is not None and unclassified == 0 else "decode_unverified"
    if unclassified:
        status, ratio = "未评价", None
    return {
        "normal_count": normal if state == "evaluated" else 0,
        "abnormal_count": abnormal if state == "evaluated" else 0,
        "unclassified_count": unclassified if state == "evaluated" else unclassified + normal + abnormal,
        "normal_ratio": ratio,
        "status": status,
        "assessment_state": state,
        "decoded_sources": sorted(decoded_sources),
        "decoded_value_counts": dict(
            sorted(decoded_counts.items(), key=lambda item: (-item[1], item[0]))[:10]
        ),
        "observed_value_counts": observed_value_counts,
        "provisional_classification": (
            {"normal_count": normal, "abnormal_count": abnormal}
            if state != "evaluated" and normal + abnormal
            else None
        ),
    }


def _coverage_ratio(start: datetime, end: datetime, actual_start: Any, actual_end: Any) -> float | None:
    if actual_start is None or actual_end is None:
        return None
    actual_start_dt = _parse_time(_json_time(actual_start) or "")
    actual_end_dt = _parse_time(_json_time(actual_end) or "")
    # ClickHouse commonly returns timezone-aware values even when the request
    # used local wall-clock strings.  Coverage is reported in that same wall
    # clock, so align awareness without shifting the displayed interval.
    if start.tzinfo is None:
        actual_start_dt = actual_start_dt.replace(tzinfo=None)
        actual_end_dt = actual_end_dt.replace(tzinfo=None)
    elif actual_start_dt.tzinfo is None:
        actual_start_dt = actual_start_dt.replace(tzinfo=start.tzinfo)
        actual_end_dt = actual_end_dt.replace(tzinfo=start.tzinfo)
    requested = (end - start).total_seconds()
    if requested <= 0:
        return None
    covered = max((min(end, actual_end_dt) - max(start, actual_start_dt)).total_seconds(), 0)
    return round(min(covered / requested * 100, 100.0), 1)


def query_spacecraft_key_parameters(
    *,
    query_runner: QueryRunner,
    satellite: str,
    start: str | datetime,
    end: str | datetime,
    config_path: str | Path,
    output_path: str | Path,
    database: str,
    table: str = DEFAULT_TABLE,
) -> dict[str, Any]:
    """Query, aggregate, validate, and persist the fixed 44-item catalog."""

    start_dt, end_dt = _parse_time(start), _parse_time(end)
    if start_dt > end_dt:
        raise KeyParameterQueryError("开始时间不能晚于结束时间")
    if start_dt.tzinfo != end_dt.tzinfo:
        raise KeyParameterQueryError("开始时间与结束时间必须使用一致的时区表达")
    # `config_path` remains in the public CLI contract for connection and
    # request handling, but it is deliberately not a source of assessment
    # rules.  The request satellite selects Taiyi's versioned profile.
    registry = load_assessment_rule_registry(satellite)
    rules = {
        parameter.code: registry.rule_for(parameter.code, scope="whole_spacecraft")
        for parameter in registry.parameters("whole_spacecraft")
        if registry.rule_for(parameter.code, scope="whole_spacecraft") is not None
    }
    mappings = {
        parameter.code: registry.display_mapping_for(
            parameter.code, scope="whole_spacecraft"
        )
        for parameter in registry.parameters("whole_spacecraft")
        if registry.display_mapping_for(
            parameter.code, scope="whole_spacecraft"
        ) is not None
    }
    criteria = {code: rule.criterion() for code, rule in rules.items()}
    catalog = catalog_entries(satellite)
    summaries = query_runner(
        build_summary_query(table=table, satellite=satellite, start=start_dt, end=end_dt)
    )
    entries_with_summaries = [
        entry for entry in catalog if _choose_summary(entry, summaries)[0] is not None
    ]
    distributions = (
        query_runner(
            build_distribution_query(
                table=table,
                satellite=satellite,
                start=start_dt,
                end=end_dt,
                entries=entries_with_summaries,
            )
        )
        if entries_with_summaries
        else []
    )
    distribution_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in distributions:
        distribution_by_code[str(row.get("source_code"))].append(row)

    items: list[dict[str, Any]] = []
    for entry in catalog:
        rule = rules.get(entry["code"])
        mapping = mappings.get(entry["code"])
        summary, matched_by = _choose_summary(entry, summaries)
        if summary is None:
            missing_item = {
                **entry,
                "matched_by": "missing",
                "valid_sample_count": 0,
                "evaluated_sample_count": 0,
                "normal_count": 0,
                "abnormal_count": 0,
                "unclassified_count": 0,
                "normal_ratio": None,
                "status": "无数据",
                "assessment_state": "missing",
            }
            if rule is not None:
                missing_item["value_domain"] = rule.value_domain
            if mapping is not None:
                missing_item["value_mapping"] = dict(mapping.values)
            items.append(missing_item)
            continue

        source_code = str(summary.get("source_code"))
        rows = distribution_by_code.get(source_code, [])
        assessment = _evaluate_distribution(
            code=entry["code"],
            rows=rows,
            rule=rule,
            mapping=mapping,
        )
        sample_count = int(summary.get("sample_count") or 0)
        distribution_sample_count = sum(
            count
            for row in rows
            if (count := int(row.get("sample_count") or 0)) > 0
        )
        if (
            entry["code"] not in rules
            and assessment["assessment_state"] == "provisional_normal"
            and assessment["normal_count"] != distribution_sample_count
        ):
            assessment.update(
                {
                    "normal_count": 0,
                    "abnormal_count": 0,
                    "unclassified_count": sample_count,
                    "normal_ratio": None,
                    "status": "未评价",
                    "assessment_state": "decode_unverified",
                    "distribution_warning": "观测分布包含空白值，已暂停状态确认。",
                }
            )
        elif distribution_sample_count != sample_count:
            assessment.update(
                {
                    "normal_count": 0,
                    "abnormal_count": 0,
                    "unclassified_count": sample_count,
                    "normal_ratio": None,
                    "status": "未评价",
                    "assessment_state": "distribution_mismatch",
                    "distribution_warning": "观测分布样本数与汇总样本数不一致，已暂停状态确认。",
                }
            )
        if assessment["assessment_state"] not in {"evaluated", "provisional_normal"}:
            # A non-evaluated parameter has no confirmed normal/abnormal
            # samples, even when ClickHouse returned valid raw observations.
            assessment["unclassified_count"] = sample_count
        item = {
            **entry,
            "source_system": str(summary.get("source_system") or ""),
            "source_name": str(summary.get("source_name") or ""),
            "source_code": source_code,
            "matched_by": matched_by,
            "valid_sample_count": sample_count,
            "evaluated_sample_count": assessment["normal_count"] + assessment["abnormal_count"],
            **assessment,
            "numeric_summary": {
                "sample_count": int(summary.get("numeric_count") or 0),
                "minimum": _json_number(summary.get("minimum")),
                "maximum": _json_number(summary.get("maximum")),
                "average": _json_number(summary.get("average")),
            },
            "categorical_sample_count": int(summary.get("categorical_count") or 0),
            "first_sample": {
                "time": _json_time(summary.get("first_time")),
                "raw_value": str(summary.get("first_raw_value") or ""),
                "value": _json_number(summary.get("first_numeric_value")),
                "value_str": str(summary.get("first_value_str") or ""),
            },
            "latest_sample": {
                "time": _json_time(summary.get("latest_time")),
                "raw_value": str(summary.get("latest_raw_value") or ""),
                "value": _json_number(summary.get("latest_numeric_value")),
                "value_str": str(summary.get("latest_value_str") or ""),
            },
            "source_status_nonzero_count": int(summary.get("nonzero_source_status_count") or 0),
            "trace": {
                "database": database,
                "table": table,
                "satellite": satellite,
                "source_code": source_code,
                "requested_time_range": {
                    "start_time": _json_time(start_dt),
                    "end_time": _json_time(end_dt),
                },
            },
        }
        if rule is not None:
            item["value_domain"] = rule.value_domain
            item["criterion"] = criteria[entry["code"]]
            item["criterion_source"] = f"registry:{satellite}/whole_spacecraft"
        if mapping is not None:
            item["value_mapping"] = dict(mapping.values)
        if item.get("provisional_classification") is None:
            item.pop("provisional_classification", None)
        items.append(item)

    warnings: list[dict[str, Any]] = []
    item_by_code = {item["code"]: item for item in items}
    for group in SHARED_RAW_DECODE_GROUPS:
        present = [item_by_code[code] for code in group if item_by_code[code]["matched_by"] != "missing"]
        if len(present) < 2:
            continue
        sources_by_raw: dict[str, set[str]] = defaultdict(set)
        codes_by_raw: dict[str, set[str]] = defaultdict(set)
        for item in present:
            rule = rules.get(item["code"])
            mapping = mappings.get(item["code"])
            for row in distribution_by_code.get(str(item.get("source_code")), []):
                raw_value = row.get("raw_value")
                if raw_value in (None, ""):
                    continue
                if mapping is not None:
                    _, source = _mapped_observation(row, mapping)
                elif rule is None:
                    _, source = _observed_value(row)
                elif rule.value_domain == "raw":
                    source = (
                        "value"
                        if _canonical_value(row.get("numeric_value")) is not None
                        else "value_str"
                        if str(row.get("value_str") or "")
                        else None
                    )
                else:
                    source = "value_str" if str(row.get("value_str") or "") else None
                if source is not None:
                    raw_label = str(raw_value)
                    sources_by_raw[raw_label].add(source)
                    codes_by_raw[raw_label].add(item["code"])
        inconsistent_codes = {
            code
            for raw_value, sources in sources_by_raw.items()
            if len(sources) > 1
            for code in codes_by_raw[raw_value]
        }
        if inconsistent_codes:
            warning = {
                "type": "shared_raw_decode_inconsistent",
                "codes": sorted(inconsistent_codes),
                "message": "同一共享原始字同时经 value 与 value_str 解码，已暂停自动状态确认。",
            }
            warnings.append(warning)
            for item in present:
                if (
                    item["code"] not in inconsistent_codes
                    or item["assessment_state"] not in {"evaluated", "provisional_normal"}
                ):
                    continue
                provisional = {
                    "normal_count": item["normal_count"],
                    "abnormal_count": item["abnormal_count"],
                }
                if provisional["normal_count"] + provisional["abnormal_count"]:
                    item["provisional_classification"] = provisional
                item["normal_count"] = 0
                item["abnormal_count"] = 0
                item["evaluated_sample_count"] = 0
                item["unclassified_count"] = item["valid_sample_count"]
                item["normal_ratio"] = None
                item["status"] = "未评价"
                item["assessment_state"] = "decode_inconsistent"
                item["decode_warning"] = warning["message"]

    actual_starts = [item.get("first_sample", {}).get("time") for item in items]
    actual_ends = [item.get("latest_sample", {}).get("time") for item in items]
    actual_starts = [value for value in actual_starts if value]
    actual_ends = [value for value in actual_ends if value]
    actual_start, actual_end = (min(actual_starts), max(actual_ends)) if actual_starts else (None, None)
    found = [item for item in items if item["matched_by"] != "missing"]
    evaluated = [
        item
        for item in items
        if item["assessment_state"] in {"evaluated", "provisional_normal"}
    ]
    normal = [item for item in evaluated if item["abnormal_count"] == 0]
    abnormal = [item for item in evaluated if item["abnormal_count"] > 0]
    payload = {
        "schema_version": SPACECRAFT_KEY_PARAMETERS_SCHEMA,
        "source": {
            "kind": "clickhouse",
            "database": database,
            "table": table,
            "time_column": "onboard_time_utc",
            "satellite_column": "id",
        },
        "request": {
            "satellite": satellite,
            "requested_time_range": {
                "start_time": _json_time(start_dt),
                "end_time": _json_time(end_dt),
            },
        },
        "actual_data_range": {"start_time": actual_start, "end_time": actual_end},
        "data_quality": {
            "expected_count": len(items),
            "found_count": len(found),
            "found_by_code_count": sum(item["matched_by"] == "code" for item in items),
            "fallback_count": sum(item["matched_by"] in {"code_alias", "name_fallback"} for item in items),
            "missing_codes": [item["code"] for item in items if item["matched_by"] == "missing"],
            "parameter_coverage_ratio": round(len(found) / len(items) * 100, 1),
            "time_coverage_ratio": _coverage_ratio(start_dt, end_dt, actual_start, actual_end),
            "decode_warnings": warnings,
        },
        "summary": {
            "expected_count": len(items),
            "found_count": len(found),
            "evaluated_count": len(evaluated),
            "normal_count": len(normal),
            "abnormal_count": len(abnormal),
            "unassessed_count": len(items) - len(evaluated),
            "normal_ratio": round(len(normal) / len(evaluated) * 100, 1) if evaluated else None,
        },
        "items": items,
    }
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_path": str(destination),
        "output_size_bytes": destination.stat().st_size,
        "expected_count": len(items),
        "found_count": len(found),
        "evaluated_count": len(evaluated),
        "missing_codes": payload["data_quality"]["missing_codes"],
        "decode_warning_count": len(warnings),
    }
