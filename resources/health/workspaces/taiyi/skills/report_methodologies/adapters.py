"""甘德原始结果到报告方法论统一模型的适配器。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .models import NormalizedTelemetryData, TelemetryMetric


_SCOPE_ALIASES = {
    "能源系统": ("电源控制系统", "能源系统", "电源控制"),
    "热控系统": ("热控分系统", "热控系统"),
    "姿轨控系统": ("姿轨控", "姿轨控系统"),
    "测传系统": ("测传分系统", "测传系统"),
    "星载路由系统": ("星载路由", "星间微波", "星载路由系统"),
}


def _unwrap(payload: Dict[str, Any]) -> tuple[Dict[str, Any], Dict[str, Any]]:
    """返回 meta 与 raw_result；兼容直接传递 raw_result 的情况。"""

    if isinstance(payload.get("raw_result"), dict):
        return payload.get("meta", {}), payload["raw_result"]
    return payload.get("meta", {}), payload


def _canonical_scope(scope: Optional[str]) -> Optional[str]:
    if not scope:
        return None
    for canonical, aliases in _SCOPE_ALIASES.items():
        if scope == canonical or scope in aliases:
            return aliases[0]
    return scope


def _find_scope_key(mapping: Dict[str, Any], scope: Optional[str]) -> Optional[str]:
    if not scope:
        return None
    canonical = _canonical_scope(scope)
    if canonical in mapping:
        return canonical
    for aliases in _SCOPE_ALIASES.values():
        if canonical == aliases[0] or scope in aliases:
            for alias in aliases:
                if alias in mapping:
                    return alias
    return scope if scope in mapping else None


def _count_values(stat_data: Dict[str, Any]) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for value, info in stat_data.items():
        if value == "遥测代号":
            continue
        if isinstance(info, dict) and isinstance(info.get("数量"), (int, float)):
            counts[str(value)] = int(info["数量"])
    return counts


def _normalize_q01(
    meta: Dict[str, Any], raw_result: Dict[str, Any], source_path: str, scope: Optional[str]
) -> NormalizedTelemetryData:
    """适配 Q01 的 key_parameters/full_data 嵌套输出。

    ``scope=None`` 表示整星范围，保留统计详情中实际返回的全部系统；
    指定 scope 时继续只返回匹配到的单个分系统。
    """

    key_parameters = raw_result.get("key_parameters", {})
    full_data = raw_result.get("full_data", {})
    statistics = full_data.get("统计详情", {})
    anomaly_details = full_data.get("异常详情", {})

    if not isinstance(statistics, dict) or not any(
        isinstance(system_data, dict) for system_data in statistics.values()
    ):
        raise ValueError(
            "Q01 缓存摘要缺少逐分系统参数统计，不能用于状态评估；请获取完整原始 Q01 数据。"
        )
    if not isinstance(anomaly_details, dict):
        raise ValueError(
            "Q01 缓存摘要缺少结构化异常明细，不能用于状态评估；请获取完整原始 Q01 数据。"
        )

    selected_scope = _find_scope_key(statistics, scope)
    selected_scopes = (
        [selected_scope]
        if selected_scope
        else list(statistics) if scope is None else []
    )
    metrics: List[TelemetryMetric] = []
    anomalies: List[Dict[str, Any]] = []

    for system_name in selected_scopes:
        for name, stat_data in statistics.get(system_name, {}).items():
            if not isinstance(stat_data, dict):
                continue
            metrics.append(
                TelemetryMetric(
                    name=name,
                    code=stat_data.get("遥测代号"),
                    category=system_name,
                    value_counts=_count_values(stat_data),
                    source_path=(
                        f"raw_result.full_data.统计详情.{system_name}.{name}"
                    ),
                )
            )

        for name, event_data in anomaly_details.get(system_name, {}).items():
            if not isinstance(event_data, dict):
                continue
            code = event_data.get("遥测代号")
            for event_type, event in event_data.items():
                if event_type == "遥测代号" or not isinstance(event, dict):
                    continue
                anomalies.append(
                    {
                        "system": system_name,
                        "name": name,
                        "code": code,
                        "type": event_type,
                        "count": int(event.get("数量", 0)),
                        "timestamps": list(event.get("时间戳", [])),
                        "source_path": (
                            f"raw_result.full_data.异常详情.{system_name}.{name}.{event_type}"
                        ),
                    }
                )

    data_range = meta.get("data_time") or key_parameters.get("数据时间") or {}
    return NormalizedTelemetryData(
        profile="q01_system_status_v1",
        scope=selected_scope if scope is not None else None,
        source_path=source_path,
        data_range=data_range,
        metrics=metrics,
        anomalies=anomalies,
        metadata={
            "data_length": key_parameters.get("数据长度"),
            "request_time": meta.get("input_time", {}),
            "satellite": meta.get("satellite"),
            "user_query": meta.get("user_query"),
            "cache_info": meta.get("cache_info"),
            "systems": selected_scopes,
        },
    )


def _normalize_subsystem(
    meta: Dict[str, Any], raw_result: Dict[str, Any], source_path: str, scope: Optional[str]
) -> NormalizedTelemetryData:
    """适配指定分系统状态查询协议 subsystem_status_v1。"""

    telemetry = raw_result.get("telemetry", [])
    if not isinstance(telemetry, list):
        raise ValueError("subsystem_status_v1 缺少 telemetry 列表")
    metrics: List[TelemetryMetric] = []
    for index, item in enumerate(telemetry):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        counts = item.get("value_counts", {})
        metrics.append(
            TelemetryMetric(
                name=item["name"],
                code=item.get("code"),
                category=item.get("category", "未分类"),
                value_counts={str(key): int(value) for key, value in counts.items()},
                samples=list(item.get("samples", [])),
                anomaly_events=list(item.get("anomaly_events", [])),
                source_path=f"raw_result.telemetry[{index}]",
            )
        )
    anomalies = [item for item in raw_result.get("anomalies", []) if isinstance(item, dict)]
    return NormalizedTelemetryData(
        profile="subsystem_status_v1",
        scope=raw_result.get("subsystem") or scope,
        source_path=source_path,
        data_range=meta.get("data_time") or raw_result.get("data_time") or {},
        metrics=metrics,
        anomalies=anomalies,
        metadata={"request_time": meta.get("input_time", {})},
    )


def _normalize_report_input(payload: Dict[str, Any], source_path: str) -> NormalizedTelemetryData:
    """适配提取器输出的轻量状态评估输入。"""

    source = payload.get("source", {})
    telemetry = payload.get("telemetry", [])
    if not isinstance(source, dict) or not isinstance(telemetry, list):
        raise ValueError("report_input_v1 缺少 source 或 telemetry")
    metrics: List[TelemetryMetric] = []
    for index, item in enumerate(telemetry):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        value_counts = item.get("value_counts", {})
        if not isinstance(value_counts, dict):
            raise ValueError(f"report_input_v1 telemetry[{index}] 的 value_counts 无效")
        metrics.append(
            TelemetryMetric(
                name=item["name"],
                code=item.get("code"),
                category=item.get("category", "未分类"),
                value_counts={str(key): int(value) for key, value in value_counts.items()},
                source_path=item.get("source_path", f"telemetry[{index}]"),
            )
        )
    return NormalizedTelemetryData(
        profile="report_input_v1",
        scope=payload.get("request", {}).get("scope"),
        source_path=str(source.get("raw_path") or source_path),
        data_range=payload.get("data_range") or {},
        metrics=metrics,
        anomalies=[item for item in payload.get("anomalies", []) if isinstance(item, dict)],
        metadata={**(payload.get("metadata") or {}), "extracted_input_path": source_path},
    )


def normalize_raw_file(
    raw_path: str | Path,
    *,
    scope: Optional[str],
    data_profile: str = "auto",
) -> NormalizedTelemetryData:
    """读取甘德原始文件并适配为统一模型。

    `auto` 只根据明确的外形检测，不通过缺失字段猜测正常状态。
    """

    path = Path(raw_path)
    with path.open(encoding="utf-8") as source:
        payload = json.load(source)
    if not isinstance(payload, dict):
        raise ValueError("甘德原始结果必须是 JSON 对象")
    if data_profile == "report_input_v1" or (
        data_profile == "auto" and payload.get("schema_version") == "report_input_v1"
    ):
        return _normalize_report_input(payload, str(path))
    meta, raw_result = _unwrap(payload)

    if data_profile == "auto":
        if "key_parameters" in raw_result and "full_data" in raw_result:
            data_profile = "q01_system_status_v1"
        elif "telemetry" in raw_result:
            data_profile = "subsystem_status_v1"
        else:
            raise ValueError("无法识别甘德原始结果数据类型")

    if data_profile == "q01_system_status_v1":
        return _normalize_q01(meta, raw_result, str(path), scope)
    if data_profile == "subsystem_status_v1":
        return _normalize_subsystem(meta, raw_result, str(path), scope)
    raise ValueError(f"不支持的数据类型: {data_profile}")
