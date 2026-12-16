"""Build a compact, traceable handoff for whole-spacecraft status reports."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import yaml

from .adapters import normalize_raw_file
from .assessment_rule_registry import load_assessment_rule_registry
from .evaluator import EvaluationRule, evaluate_metrics


SPACECRAFT_INPUT_SCHEMA = "spacecraft_status_input_v1"

def _load_config_rules(
    config_path: str | Path,
    *,
    satellite: str | None = None,
) -> tuple[dict[str, EvaluationRule], dict[str, str]]:
    """Load whole-spacecraft rules from the Taiyi registry, never Gande YAML."""

    registry_satellite = satellite or _load_clickhouse_satellite_id(config_path)
    if not registry_satellite:
        raise ValueError("无法确定整星评估的 ClickHouse 卫星 ID")
    registry = load_assessment_rule_registry(registry_satellite)
    rules: dict[str, EvaluationRule] = {}
    criteria: dict[str, str] = {}
    for parameter in registry.parameters("whole_spacecraft"):
        rule = registry.rule_for(parameter.code, scope="whole_spacecraft")
        if rule is None:
            continue
        rules[parameter.code] = EvaluationRule(
            kind="discrete",
            normal_values=set(rule.normal_values),
            abnormal_values=set(rule.abnormal_values),
            allowed_values=set(rule.normal_values | rule.abnormal_values),
            source=f"registry:{registry_satellite}/whole_spacecraft",
        )
        criteria[parameter.code] = rule.criterion()
    return rules, criteria


def _load_clickhouse_satellite_id(config_path: str | Path) -> str | None:
    """Read the technical ClickHouse satellite ID without exposing connection data."""

    with Path(config_path).open(encoding="utf-8") as source:
        config = yaml.safe_load(source) or {}
    clickhouse = config.get("clickhouse", {})
    satellite_id = clickhouse.get("satellite_id") if isinstance(clickhouse, dict) else None
    return str(satellite_id) if satellite_id not in (None, "") else None


def _timestamp_summary(event: dict[str, Any]) -> dict[str, Any]:
    timestamps = [str(item) for item in event.get("timestamps", []) if item]
    payload = {
        "system": event.get("system"),
        "name": event.get("name"),
        "code": event.get("code"),
        "type": event.get("type"),
        "count": int(event.get("count", 0)),
        "timestamp_count": len(timestamps),
        "source_path": event.get("source_path"),
    }
    if timestamps:
        payload.update({"first_time": min(timestamps), "latest_time": max(timestamps)})
    return payload


def _timestamp_signature(event: dict[str, Any]) -> str | None:
    timestamps = event.get("timestamps", [])
    if not isinstance(timestamps, list) or not timestamps:
        return None
    digest = hashlib.sha256()
    for timestamp in timestamps:
        digest.update(str(timestamp).encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _coincident_groups(events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        signature = _timestamp_signature(event)
        if signature:
            grouped[(len(event.get("timestamps", [])), signature)].append(event)
    result = []
    for (count, signature), members in grouped.items():
        if len(members) < 2:
            continue
        result.append(
            {
                "timestamp_count": count,
                "timestamp_signature": signature[:16],
                "first_time": min(
                    str(timestamp)
                    for item in members
                    for timestamp in item["timestamps"]
                ),
                "latest_time": max(
                    str(timestamp)
                    for item in members
                    for timestamp in item["timestamps"]
                ),
                "events": [
                    {
                        "system": item.get("system"),
                        "name": item.get("name"),
                        "code": item.get("code"),
                        "type": item.get("type"),
                        "source_path": item.get("source_path"),
                    }
                    for item in members
                ],
            }
        )
    return sorted(result, key=lambda item: (-len(item["events"]), -item["timestamp_count"]))


def _coverage_ratio(requested: dict[str, Any], actual: dict[str, Any]) -> float | None:
    try:
        requested_start = datetime.fromisoformat(str(requested["start_time"]))
        requested_end = datetime.fromisoformat(str(requested["end_time"]))
        actual_start = datetime.fromisoformat(str(actual["开始时间"]))
        actual_end = datetime.fromisoformat(str(actual["结束时间"]))
    except (KeyError, TypeError, ValueError):
        return None
    requested_seconds = (requested_end - requested_start).total_seconds()
    actual_seconds = (actual_end - actual_start).total_seconds()
    if requested_seconds <= 0 or actual_seconds < 0:
        return None
    return round(min(actual_seconds / requested_seconds * 100, 100.0), 1)


def extract_spacecraft_status_input(
    *,
    raw_path: str | Path,
    output_path: str | Path,
    config_path: str | Path,
) -> dict[str, Any]:
    """Parse a Q01 raw result once and write the compact Taiyi handoff."""

    source = Path(raw_path).resolve()
    destination = Path(output_path).resolve()
    normalized = normalize_raw_file(source, scope=None, data_profile="q01_system_status_v1")
    clickhouse_satellite_id = _load_clickhouse_satellite_id(config_path)
    if not clickhouse_satellite_id:
        raise ValueError("无法确定整星评估的 ClickHouse 卫星 ID")
    registry = load_assessment_rule_registry(clickhouse_satellite_id)
    rules, criteria = _load_config_rules(config_path, satellite=clickhouse_satellite_id)
    events_by_code: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in normalized.anomalies:
        if event.get("code"):
            events_by_code[str(event["code"])].append(event)

    catalog = {
        parameter.code: {
            "catalog_system": parameter.system or "",
            "catalog_name": parameter.name,
        }
        for parameter in registry.parameters("whole_spacecraft")
    }
    metric_by_code = {metric.code: metric for metric in normalized.metrics if metric.code}
    key_items = []
    for code, definition in catalog.items():
        metric = metric_by_code.get(code)
        if metric is None:
            continue
        valid_count = sum(metric.value_counts.values())
        assessment = evaluate_metrics([metric], {code: rules[code]} if code in rules else {})[0]
        if assessment.assessment_state == "evaluated":
            normal_count = assessment.normal_count
            abnormal_count = assessment.abnormal_count
            unclassified_count = 0
            status = "建议关注" if assessment.status == "提示" else assessment.status
            ratio = assessment.normal_ratio
            basis = assessment.rule_source
        else:
            normal_count = 0
            abnormal_count = 0
            unclassified_count = valid_count
            status, ratio = "未评价", None
            basis = assessment.rule_source or f"registry:{clickhouse_satellite_id}/whole_spacecraft"
        item = {
            "system": metric.category,
            "catalog_system": definition["catalog_system"],
            "name": metric.name or definition["catalog_name"],
            "code": code,
            "valid_sample_count": valid_count,
            "normal_count": normal_count,
            "abnormal_count": abnormal_count,
            "unclassified_count": unclassified_count,
            "normal_ratio": ratio,
            "status": status,
            "assessment_state": assessment.assessment_state,
            "assessment_basis": basis,
            "value_counts": metric.value_counts,
            "source_path": metric.source_path,
            "anomaly_evidence": [
                _timestamp_summary(event) for event in events_by_code.get(code, [])
            ],
        }
        if code in criteria:
            item["criterion"] = criteria[code]
        key_items.append(item)

    systems = []
    system_names = list(normalized.metadata.get("systems") or [])
    for event in normalized.anomalies:
        event_system = event.get("system")
        if event_system and event_system not in system_names:
            system_names.append(event_system)
    for system_name in system_names:
        metrics = [metric for metric in normalized.metrics if metric.category == system_name]
        events = [event for event in normalized.anomalies if event.get("system") == system_name]
        systems.append(
            {
                "name": system_name,
                "metric_count": len(metrics),
                "anomalous_metric_count": len(
                    {(event.get("code"), event.get("name")) for event in events}
                ),
                "anomaly_occurrence_count": sum(int(event.get("count", 0)) for event in events),
                "key_parameters": [item for item in key_items if item["system"] == system_name],
                "anomalies": sorted(
                    (_timestamp_summary(event) for event in events),
                    key=lambda item: (-item["count"], str(item.get("name"))),
                ),
                "source_paths": {
                    "statistics": f"raw_result.full_data.统计详情.{system_name}",
                    "anomalies": f"raw_result.full_data.异常详情.{system_name}",
                },
            }
        )

    evaluated = [item for item in key_items if item["normal_ratio"] is not None]
    normal = [item for item in evaluated if item["abnormal_count"] == 0]
    abnormal = [item for item in evaluated if item["abnormal_count"] > 0]
    requested = normalized.metadata.get("request_time") or {}
    coverage_ratio = _coverage_ratio(requested, normalized.data_range)
    payload = {
        "schema_version": SPACECRAFT_INPUT_SCHEMA,
        "source": {
            "raw_path": str(source),
            "raw_size_bytes": source.stat().st_size,
            "data_profile": normalized.profile,
        },
        "request": {
            "satellite": normalized.metadata.get("satellite"),
            "clickhouse_satellite_id": clickhouse_satellite_id,
            "user_query": normalized.metadata.get("user_query"),
            "requested_time_range": requested,
        },
        "actual_data_range": normalized.data_range,
        "data_quality": {
            "data_length": normalized.metadata.get("data_length"),
            "time_coverage_ratio": coverage_ratio,
            "cache_info": normalized.metadata.get("cache_info"),
            "critical_parameter_expected_count": len(catalog),
            "critical_parameter_found_count": len(key_items),
            "critical_parameter_missing_codes": sorted(set(catalog) - set(metric_by_code)),
        },
        "overall": {
            "system_count": len(system_names),
            "system_names": system_names,
            "metric_count": len(normalized.metrics),
            "anomalous_metric_count": len(
                {(event.get("system"), event.get("code"), event.get("name")) for event in normalized.anomalies}
            ),
            "anomaly_occurrence_count": sum(
                int(event.get("count", 0)) for event in normalized.anomalies
            ),
        },
        "key_parameters": {
            "expected_count": len(catalog),
            "found_count": len(key_items),
            "evaluated_count": len(evaluated),
            "normal_count": len(normal),
            "abnormal_count": len(abnormal),
            "normal_ratio": round(len(normal) / len(evaluated) * 100, 1) if evaluated else None,
            "items": key_items,
        },
        "systems": systems,
        "cross_validation_evidence": {
            "coincident_event_groups": _coincident_groups(normalized.anomalies)
        },
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "output_path": str(destination),
        "output_size_bytes": destination.stat().st_size,
        "system_count": len(system_names),
        "metric_count": len(normalized.metrics),
        "key_parameter_count": len(key_items),
        "anomaly_metric_count": payload["overall"]["anomalous_metric_count"],
    }
