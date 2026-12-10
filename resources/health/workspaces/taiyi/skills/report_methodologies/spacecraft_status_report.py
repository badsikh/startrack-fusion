"""整星状态评估的精简上下文、确定性 Markdown 渲染与归档。"""

from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .md_to_pdf import convert_md_to_pdf
from .report_presentation import load_presentation, render_presentation


REPORT_CONTEXT_SCHEMA = "spacecraft_status_report_context_v1"
PROSE_SCHEMA = "spacecraft_status_prose_v1"
_RUN_ID_RE = re.compile(r"^\d{8}_\d{6}$")
_FORBIDDEN_TEXT_RE = re.compile(r"(?:\bNAN\b|\{[^{}]+\}|分系统1/2/x)", re.IGNORECASE)
_REGISTERED_SUBSYSTEMS = [
    "测传分系统",
    "电源控制系统",
    "热控分系统",
    "姿轨控",
    "综合电子",
]
TELEMETRY_DEFINITIONS = {
    "TMC009_b1": "0：失锁；1：锁定",
    "TMC009_b2": "0：失锁；1：锁定",
    "TMC009_b3": "0：未同步；1：同步",
    "TMC039_b1": "0：失锁；1：锁定",
    "TMC039_b2": "0：失锁；1：锁定",
    "TMC039_b3": "0：未同步；1：同步",
    "TMU009": "无",
    "TMU012": "无",
    "TMU024_b6": "无",
    "TMU022": "无",
    "TMU106_b0": "1：超时；0：帧格式错误",
    "TMU106_b1": "无",
    "TMU091": "无",
    "TMU036": "无",
    "TMU014": "无",
    "TMU227": "无",
    "TMU228": "无",
    "TMU431_b0": "无",
    "TMU441": "无",
    "TMU017": "85：能源正常；170：能源异常",
    "TMU143": "无",
    "TMU145": "无",
    "TMH025": "无",
    "TMK4011": "0：未预警；1：预警",
    "TMK4017": "0：不锁定；1：锁定",
    "TMK7705": "33：双星敏+陀螺；17：单星敏+陀螺；1：陀螺积分；32：双星敏；16：单星敏；49：太敏+陀螺；255：定姿故障；0：找太阳或初态无基准",
    "TMK4004": "0：主动段不控模式；1：磁阻尼模式；2：帆板展开等待模式；3：安全对日模式；19：三轴稳定对地模式；21：轨控模式；17：三轴稳定对日模式",
    "TMK4817": "0：无法定角速度；1：EKF；2：陀螺；3：双星敏差分；4：单星敏差分",
    "TMK4014": "0：未触发；1：触发",
    "TMK4020": "无",
    "TMK4021": "无",
    "TMK4022": "无",
    "TMK4023": "255：有效；3：通讯异常；240：数据卡死；12：内部状态无效；0：角速度超限；15：与上一拍判比未通过",
    "TMK4024": "无",
    "TMK4025": "无",
    "TMK4026": "无",
    "TMK4027": "255：有效；3：通讯异常；240：数据卡死；12：内部状态无效；0：角速度超限；15：与上一拍判比未通过",
    "TMK4409": "无",
    "TMK4608": "255：有效；3：通讯异常；48：数据卡死；12：内部状态无效；192：四元数平方和超差；15：与上一拍判比通不过；0：默认值",
    "TMK4619": "255：有效；3：通讯异常；48：0数据卡死；12：内部状态无效；192：四元数平方和超差；15：与上一拍判比通不过；0：默认值",
    "TMK4314": "无",
    "TMK4315": "0：正常；1：故障",
    "TMK4316": "0：正常；1：故障",
    "TMK4317": "0：正常；1：故障",
}
_FORBIDDEN_PROSE_RE = re.compile(
    r"(?:\||```|REPORT_ARTIFACT|[%％]|\b\d+\s*/\s*\d+\b|"
    r"(?:^|\s)/(?:data|home|tmp)/|\b(?:python3|bash|sh)\s)",
    re.IGNORECASE,
)
_WHOLE_SPACECRAFT_CRITICAL_CODES = {"TMU017", "TMU014", "TMK4011", "TMK4014"}
MAX_OBSERVED_VALUE_COUNT_DISPLAY = 10


class ReportContractError(ValueError):
    """Raised when report inputs do not satisfy the handoff contract."""


def _require_object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ReportContractError(f"{label} 必须是 JSON 对象")
    return value


def _time_value(time_range: dict[str, Any], which: str) -> str | None:
    keys = ("start_time", "开始时间", "start") if which == "start" else (
        "end_time",
        "结束时间",
        "end",
    )
    for key in keys:
        value = time_range.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _canonical_time(value: str | None) -> str | None:
    if not value:
        return None
    return value.replace("T", " ")[:19]


def _validate_source_contracts(
    status_input: dict[str, Any], key_parameters: dict[str, Any]
) -> None:
    if status_input.get("schema_version") != "spacecraft_status_input_v1":
        raise ReportContractError("状态输入必须是 spacecraft_status_input_v1")
    if key_parameters.get("schema_version") != "spacecraft_key_parameters_v1":
        raise ReportContractError("关键参数输入必须是 spacecraft_key_parameters_v1")

    status_request = _require_object(status_input.get("request"), "状态输入 request")
    key_request = _require_object(key_parameters.get("request"), "关键参数输入 request")
    status_satellite = status_request.get("clickhouse_satellite_id")
    key_satellite = key_request.get("satellite")
    if not status_satellite or not key_satellite:
        raise ReportContractError("两份输入都必须提供 ClickHouse 卫星技术 ID")
    if str(status_satellite) != str(key_satellite):
        raise ReportContractError("两份输入的卫星不一致")

    status_range = _require_object(
        status_request.get("requested_time_range"), "状态输入 requested_time_range"
    )
    key_range = _require_object(
        key_request.get("requested_time_range"), "关键参数输入 requested_time_range"
    )
    for which, label in (("start", "开始时间"), ("end", "结束时间")):
        status_value = _canonical_time(_time_value(status_range, which))
        key_value = _canonical_time(_time_value(key_range, which))
        if status_value and key_value and status_value != key_value:
            raise ReportContractError(f"两份输入的请求{label}不一致")


def _compact_anomaly(event: dict[str, Any]) -> dict[str, Any]:
    return {
        key: event.get(key)
        for key in ("system", "name", "code", "type", "count", "first_time", "latest_time")
        if event.get(key) not in (None, "")
    }


def _compact_system(system: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": str(system.get("name") or ""),
        "metric_count": int(system.get("metric_count") or 0),
        "anomalous_metric_count": int(system.get("anomalous_metric_count") or 0),
        "anomaly_occurrence_count": int(system.get("anomaly_occurrence_count") or 0),
        "anomalies": [
            _compact_anomaly(event)
            for event in system.get("anomalies") or []
            if isinstance(event, dict) and event.get("name") and event.get("code")
        ],
    }


def _compact_cross_validation(status_input: dict[str, Any]) -> list[dict[str, Any]]:
    evidence = status_input.get("cross_validation_evidence") or {}
    groups = evidence.get("coincident_event_groups") or []
    compact = []
    for group in groups:
        if not isinstance(group, dict):
            continue
        compact.append(
            {
                "first_time": group.get("first_time"),
                "latest_time": group.get("latest_time"),
                "events": [
                    _compact_anomaly(event)
                    for event in group.get("events") or []
                    if isinstance(event, dict) and event.get("name") and event.get("code")
                ],
            }
        )
    return compact


def _normalise_observed_value_label(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            return None
    label = re.sub(r"[\r\n]+", " ", str(value)).strip()
    if not label or re.search(r"\bNAN\b", label, re.IGNORECASE):
        return None
    try:
        if not math.isfinite(float(label)):
            return None
    except ValueError:
        pass
    return label


def _bounded_observed_value_counts(value: Any) -> dict[str, int]:
    """Retain the deterministic top valid observations for provisional display."""

    if not isinstance(value, dict):
        return {}
    counts: dict[str, int] = {}
    for observed_value, count in value.items():
        label = _normalise_observed_value_label(observed_value)
        if label is None or isinstance(count, bool) or not isinstance(count, int):
            continue
        if count <= 0:
            continue
        counts[label] = counts.get(label, 0) + count
    return dict(
        sorted(counts.items(), key=lambda item: (-item[1], item[0]))[
            :MAX_OBSERVED_VALUE_COUNT_DISPLAY
        ]
    )


def _compact_key_item(item: dict[str, Any]) -> dict[str, Any] | None:
    name = str(item.get("catalog_name") or "").strip()
    code = str(item.get("code") or "").strip()
    if item.get("assessment_state") == "missing" or not name or not code:
        return None
    if name.upper() == "NAN" or code.upper() == "NAN":
        return None
    if not isinstance(item.get("trace"), dict) or not item.get("source_code"):
        return None
    fields = (
        "catalog_system",
        "catalog_name",
        "code",
        "valid_sample_count",
        "normal_count",
        "abnormal_count",
        "unclassified_count",
        "normal_ratio",
        "status",
        "assessment_state",
        "criterion",
        "value_domain",
        "value_mapping",
        "numeric_summary",
        "first_sample",
        "latest_sample",
    )
    compact = {key: item.get(key) for key in fields if key in item}
    compact["observed_value_counts"] = _bounded_observed_value_counts(
        item.get("observed_value_counts")
    )
    return compact


def determine_overall_qualitative(
    summary: dict[str, Any], items: list[dict[str, Any]], time_coverage_ratio: Any
) -> str:
    """Aggregate the displayed subsystem lamps into the spacecraft conclusion."""

    del summary, time_coverage_ratio
    items_by_system: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        name = str(item.get("catalog_system") or "未归类")
        items_by_system.setdefault(name, []).append(item)
    lamps = [
        _subsystem_key_summary(system_items)[0]
        for system_items in items_by_system.values()
    ]

    if "🔴" in lamps:
        return "需立即处理"
    if "🟡" in lamps:
        return "需排查"
    if "⚪" in lamps or not lamps:
        return "数据不足"
    return "正常"


def build_report_context(
    status_input: dict[str, Any], key_parameters: dict[str, Any]
) -> dict[str, Any]:
    """Build the only JSON payload that the prose-generating model may read."""

    status_input = _require_object(status_input, "状态输入")
    key_parameters = _require_object(key_parameters, "关键参数输入")
    _validate_source_contracts(status_input, key_parameters)

    status_request = status_input["request"]
    status_quality = _require_object(status_input.get("data_quality") or {}, "状态数据质量")
    key_quality = _require_object(key_parameters.get("data_quality") or {}, "关键参数数据质量")
    summary = _require_object(key_parameters.get("summary") or {}, "关键参数 summary")
    systems = [
        _compact_system(system)
        for system in status_input.get("systems") or []
        if isinstance(system, dict) and system.get("name")
    ]
    if not systems:
        raise ReportContractError("状态输入未包含实际系统")

    items = []
    omitted_untraceable_codes = []
    for item in key_parameters.get("items") or []:
        if not isinstance(item, dict):
            continue
        compact = _compact_key_item(item)
        if compact is not None:
            items.append(compact)
        elif (
            item.get("assessment_state") != "missing"
            and item.get("catalog_name")
            and item.get("code")
            and (not isinstance(item.get("trace"), dict) or not item.get("source_code"))
        ):
            omitted_untraceable_codes.append(str(item["code"]))

    warnings = []
    for warning in key_quality.get("decode_warnings") or []:
        if isinstance(warning, dict):
            warnings.append(
                {
                    "codes": [str(code) for code in warning.get("codes") or []],
                    "message": str(warning.get("message") or ""),
                }
            )

    key_context = {
        "actual_data_range": key_parameters.get("actual_data_range") or {},
        "data_quality": {
            key: key_quality.get(key)
            for key in (
                "expected_count",
                "found_count",
                "missing_codes",
                "parameter_coverage_ratio",
                "time_coverage_ratio",
            )
        },
        "omitted_untraceable_codes": sorted(set(omitted_untraceable_codes)),
        "decode_warnings": warnings,
        "summary": summary,
        "items": items,
    }
    return {
        "schema_version": REPORT_CONTEXT_SCHEMA,
        "request": {
            "satellite": status_request.get("satellite"),
            "clickhouse_satellite_id": status_request.get("clickhouse_satellite_id"),
            "requested_time_range": status_request.get("requested_time_range") or {},
        },
        "status": {
            "actual_data_range": status_input.get("actual_data_range") or {},
            "data_quality": {
                "data_length": status_quality.get("data_length"),
                "time_coverage_ratio": status_quality.get("time_coverage_ratio"),
                "cache_hit_days": (status_quality.get("cache_info") or {}).get("hit_days"),
            },
            "overall": status_input.get("overall") or {},
            "systems": systems,
            "cross_validation_groups": _compact_cross_validation(status_input),
        },
        "key_parameters": key_context,
        "overall_qualitative": determine_overall_qualitative(
            summary, items, key_quality.get("time_coverage_ratio")
        ),
        "prose_contract": {
            "schema_version": PROSE_SCHEMA,
            "required_system_names": [system["name"] for system in systems],
            "overall_summary_sentences": "2～3",
            "recommendation_count": "1～3",
            "prohibit_statistics_and_tables": True,
        },
    }


def _validate_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReportContractError(f"{label} 必须是非空字符串")
    text = " ".join(value.strip().split())
    if _FORBIDDEN_TEXT_RE.search(text) or _FORBIDDEN_PROSE_RE.search(text):
        raise ReportContractError(f"{label} 包含禁止内容")
    return text.replace("~", "～")


def validate_prose(
    context: dict[str, Any], prose: dict[str, Any]
) -> dict[str, Any]:
    if context.get("schema_version") != REPORT_CONTEXT_SCHEMA:
        raise ReportContractError(f"上下文必须是 {REPORT_CONTEXT_SCHEMA}")
    if prose.get("schema_version") != PROSE_SCHEMA:
        raise ReportContractError(f"文案必须是 {PROSE_SCHEMA}")
    required = context.get("prose_contract", {}).get("required_system_names") or []
    summaries = _require_object(prose.get("subsystem_summaries"), "subsystem_summaries")
    if set(summaries) != set(required):
        missing = sorted(set(required) - set(summaries))
        extra = sorted(set(summaries) - set(required))
        details = []
        if missing:
            details.append("缺少系统: " + ", ".join(missing))
        if extra:
            details.append("未知系统: " + ", ".join(extra))
        raise ReportContractError("分系统文案与实际系统不一致；" + "；".join(details))

    normalized_summaries = {}
    for name in required:
        value = _require_object(summaries[name], f"{name} 文案")
        normalized_summaries[name] = {
            key: _validate_text(value.get(key), f"{name}.{key}")
            for key in (
                "status_summary",
                "operational_performance",
                "continuing_attention",
            )
        }
    recommendations = prose.get("recommendations")
    if not isinstance(recommendations, list) or not 1 <= len(recommendations) <= 3:
        raise ReportContractError("recommendations 必须包含 1～3 条建议")
    return {
        "schema_version": PROSE_SCHEMA,
        "overall_summary": _validate_text(prose.get("overall_summary"), "overall_summary"),
        "subsystem_summaries": normalized_summaries,
        "recommendations": [
            _validate_text(value, f"recommendations[{index}]")
            for index, value in enumerate(recommendations)
        ],
    }


def _display_time(value: Any) -> str:
    if value in (None, ""):
        return "未提供"
    rendered = str(value).replace("T", " ").replace("+08:00", "")
    match = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", rendered)
    if match:
        return match.group(1)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", rendered):
        return f"{rendered} 00:00:00"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", rendered):
        return f"{rendered}:00"
    return rendered


def _display_ratio(value: Any) -> str:
    if value in (None, ""):
        return "-"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "-"
    return "-" if not math.isfinite(number) else f"{number:.1f}%"


def _blockquote(lines: list[str], label: str, text: str) -> None:
    lines.extend([f"> **{label}**：{line}" if index == 0 else f"> {line}" for index, line in enumerate(text.splitlines())])


def _display_number(value: Any) -> str:
    if value in (None, ""):
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "—"
    return str(int(number)) if number.is_integer() else repr(number)


def _display_pair(first: Any, latest: Any, *, labels: bool = False) -> str:
    first_text = _display_number(first)
    latest_text = _display_number(latest)
    if first_text == "—" and latest_text == "—":
        return "—"
    if first_text == latest_text or latest_text == "—":
        return first_text
    if first_text == "—":
        return latest_text
    if labels:
        return f"首：{first_text}；末：{latest_text}"
    return f"{first_text} ～ {latest_text}"


def _display_telemetry_values(item: dict[str, Any]) -> str:
    first = item.get("first_sample") or {}
    latest = item.get("latest_sample") or {}
    return _escape_markdown_table_value(
        _display_pair(first.get("raw_value"), latest.get("raw_value"), labels=True)
    )


def _display_real_values(item: dict[str, Any]) -> str:
    value_mapping = _display_value_mapping(item.get("value_mapping"))
    if value_mapping is not None:
        return value_mapping
    first = item.get("first_sample")
    first = first if isinstance(first, dict) else {}
    latest = item.get("latest_sample")
    latest = latest if isinstance(latest, dict) else {}
    if item.get("value_domain") == "state_text":
        state_values = _display_pair(
            first.get("value_str"), latest.get("value_str"), labels=True
        )
        if state_values != "—":
            return _escape_markdown_table_value(state_values)
    numeric = item.get("numeric_summary")
    numeric = numeric if isinstance(numeric, dict) else {}
    minimum = numeric.get("minimum")
    maximum = numeric.get("maximum")
    if minimum not in (None, "") or maximum not in (None, ""):
        return _escape_markdown_table_value(_display_pair(minimum, maximum))
    return _escape_markdown_table_value(
        _display_pair(
            first.get("value") if first.get("value") is not None else first.get("value_str"),
            latest.get("value") if latest.get("value") is not None else latest.get("value_str"),
            labels=True,
        )
    )


def _escape_markdown_table_value(value: str) -> str:
    value = re.sub(r"[\r\n]+", " ", value).strip()
    if re.search(r"\b(?:nan|inf(?:inity)?)\b", value, re.IGNORECASE):
        return "—"
    try:
        if not math.isfinite(float(value)):
            return "—"
    except ValueError:
        pass
    return value.replace("\\", r"\\").replace("|", r"\|")


def _display_value_mapping(value: Any) -> str | None:
    if not isinstance(value, dict) or not value:
        return None
    pairs: list[str] = []
    for raw_value, label in value.items():
        raw_text = _normalise_observed_value_label(raw_value)
        label_text = _normalise_observed_value_label(label)
        if raw_text is None or label_text is None:
            return None
        pairs.append(
            f"{_escape_markdown_table_value(raw_text)}＝"
            f"{_escape_markdown_table_value(label_text)}"
        )
    return "；".join(pairs) or None


def _display_observed_value_counts(value: Any) -> str:
    counts = _bounded_observed_value_counts(value)
    return "／".join(
        f"{_escape_markdown_table_value(observed_value)}（{count}）"
        for observed_value, count in counts.items()
    ) or "—"


def _display_key_parameter_result(item: dict[str, Any]) -> str:
    has_value_mapping = _display_value_mapping(item.get("value_mapping")) is not None
    ratio = _display_ratio(item.get("normal_ratio"))
    should_display_ratio = (
        item.get("assessment_state") == "evaluated"
        or (not has_value_mapping and ratio != "-")
    )
    if not should_display_ratio:
        return _display_observed_value_counts(item.get("observed_value_counts"))
    normal_count = int(item.get("normal_count") or 0)
    valid_sample_count = int(item.get("valid_sample_count") or 0)
    return (
        f"{ratio}（{normal_count}/{valid_sample_count}）"
        if ratio != "-"
        else f"未评价（{normal_count}/{valid_sample_count}）"
    )


def _display_key_parameter_distribution(item: dict[str, Any]) -> str:
    definition = TELEMETRY_DEFINITIONS.get(str(item.get("code") or ""), "无")
    if definition != "无":
        return _display_observed_value_counts(item.get("observed_value_counts"))
    return _display_real_values(item)


def _display_evaluable_normal_ratio(item: dict[str, Any]) -> str:
    if item.get("assessment_state") != "evaluated":
        return "-"
    ratio = _display_ratio(item.get("normal_ratio"))
    if ratio == "-":
        return "-"
    return (
        f"{ratio}（{int(item.get('normal_count') or 0)}/"
        f"{int(item.get('valid_sample_count') or 0)}）"
    )


def _status_lamp(normal_ratio: float | None) -> str:
    if normal_ratio is None:
        return "⚪"
    if normal_ratio >= 80.0:
        return "🟢"
    if normal_ratio >= 50.0:
        return "🟡"
    return "🔴"


def _overall_qualitative_lamp(qualitative: str) -> str:
    if qualitative in ("整星状态健康", "正常"):
        return "🟢"
    if qualitative in ("需关注", "需排查"):
        return "🟡"
    if qualitative in ("需立即处理",):
        return "🔴"
    return "⚪"


def _subsystem_key_summary(items: list[dict[str, Any]]) -> tuple[str, str, str, str]:
    evaluated = [
        item
        for item in items
        if item.get("assessment_state") in {"evaluated", "provisional_normal"}
        and int(item.get("normal_count") or 0) + int(item.get("abnormal_count") or 0) > 0
    ]
    normal_count = sum(int(item.get("normal_count") or 0) for item in evaluated)
    evaluated_count = sum(
        int(item.get("normal_count") or 0) + int(item.get("abnormal_count") or 0)
        for item in evaluated
    )
    ratio_value = normal_count / evaluated_count * 100 if evaluated_count else None
    normal_ratio = _display_ratio(ratio_value) if ratio_value is not None else "未评价"
    alert_items = [
        item for item in items if str(item.get("status") or "") in {"需排查", "异常", "建议关注", "需关注"}
    ]
    if ratio_value is None:
        decision = "未评价"
    elif ratio_value >= 80.0:
        decision = "正常"
    else:
        decision = "建议关注" if ratio_value >= 50.0 else "需排查"
    representative = "无"
    if alert_items:
        item = next(
            (item for item in alert_items if str(item.get("status")) in {"需排查", "异常"}),
            alert_items[0],
        )
        representative = f"{item['catalog_name']}（{item.get('status')}）"
    return _status_lamp(ratio_value), normal_ratio, representative, decision


def _render_spacecraft_status_legacy(
    context: dict[str, Any],
    prose: dict[str, Any],
    *,
    generated_at: datetime | None = None,
) -> str:
    """Render all statistics and Markdown structure without model-authored markup."""

    normalized = validate_prose(context, prose)
    generated_at = generated_at or datetime.now()
    request = context["request"]
    requested = request.get("requested_time_range") or {}
    status = context["status"]
    actual = status.get("actual_data_range") or {}
    overall = status.get("overall") or {}
    key_parameters = context["key_parameters"]
    summary = key_parameters.get("summary") or {}
    quality = key_parameters.get("data_quality") or {}
    systems = status.get("systems") or []

    items = key_parameters.get("items") or []
    key_sample_count = int(status.get("data_quality", {}).get("data_length") or 0)
    total_sample_count = sum(int(item.get("valid_sample_count") or 0) for item in items)
    system_names: list[str] = []
    for item in items:
        catalog_system = str(item.get("catalog_system") or "未归类")
        if catalog_system not in system_names:
            system_names.append(catalog_system)
    items_by_system = {
        name: [item for item in items if str(item.get("catalog_system") or "未归类") == name]
        for name in system_names
    }

    lines = [
        "# 整星状态概览报告",
        "",
        "> 模板版本: v1.7 | 最后更新: 2026-07-28",
        "> 数据来源: 分系统状态总结使用甘德 raw 的 `spacecraft_status_input_v1` 轻量结果；关键参数表只使用 ClickHouse 的 `spacecraft_key_parameters_v1` 聚合结果。",
        "",
        "---",
        "",
        "## 报告信息",
        "",
        "| 项目 | 内容 | 项目 | 内容 |",
        "|:---|:---|:---|:---|",
        (
            f"| 卫星名称 | {request.get('satellite') or '未提供'} | 评估周期 | "
            f"{_display_time(_time_value(requested, 'start'))} ～ "
            f"{_display_time(_time_value(requested, 'end'))} |"
        ),
        (
            f"| 实际数据覆盖 | {_display_time(_time_value(actual, 'start'))} ～ "
            f"{_display_time(_time_value(actual, 'end'))} | 数据量 | {total_sample_count} 条 |"
        ),
        (
            f"| 报告生成时间 | {generated_at.strftime('%Y-%m-%d %H:%M:%S')} | "
            "评估类型 | 整星状态评估 |"
        ),
        "",
        "---",
        "",
        "## 一、整星状态总结",
        "",
        "| 项目 | 内容 |",
        "|:---|:---|",
        f"| 整星状态 | {_overall_qualitative_lamp(context['overall_qualitative'])} {context['overall_qualitative']} |",
        (
            "| 请求时间范围 | "
            f"{_display_time(_time_value(requested, 'start'))} ～ {_display_time(_time_value(requested, 'end'))} |"
        ),
        (
            "| 实际数据覆盖 | "
            f"{_display_time(_time_value(actual, 'start'))} ～ {_display_time(_time_value(actual, 'end'))} |"
        ),
        f"| 样本总数量 / 关键遥测样本量 | {total_sample_count} 条 / {key_sample_count} 条 |",
        (
            "| 实际遥测指标 / 关键遥测指标 | "
            f"{int(overall.get('metric_count') or 0)} / {int(summary.get('expected_count') or 0)} |"
        ),
        "",
        f"**状态描述**：{normalized['overall_summary']}",
        "",
        "---",
        "",
        "## 二、关键参数",
        "",
        "| 分系统 | 状态灯 | 关键参数正常率 | 代表性异常 | 综合判断 |",
        "|:---|:---:|---:|:---|:---|",
    ]
    for name in system_names:
        lamp, normal_ratio, representative, decision = _subsystem_key_summary(items_by_system[name])
        lines.append(f"| {name} | {lamp} | {normal_ratio} | {representative} | {decision} |")
    lines.append("")
    missing_codes = [str(code) for code in quality.get("missing_codes") or []]
    missing_text = "、".join(missing_codes) if missing_codes else "无"
    warning_codes = sorted(
        {
            str(code)
            for warning in key_parameters.get("decode_warnings") or []
            for code in warning.get("codes") or []
        }
    )
    warning_text = "、".join(warning_codes) if warning_codes else "无"
    untraceable_codes = [
        str(code) for code in key_parameters.get("omitted_untraceable_codes") or []
    ]
    untraceable_text = "、".join(untraceable_codes) if untraceable_codes else "无"
    for name in system_names:
        lines.extend([f"### {name}", ""])
        lines.extend(
            [
                "| 参数名称 | 遥测代号 | 真实值取值/范围 | 正常比例/分布 |",
                "|:---|:---|:---|:---|",
            ]
        )
        system_items = items_by_system[name]
        if not system_items:
            lines.append("| 无可追溯关键遥测 | — | — | — |")
        for item in system_items:
            lines.append(
                f"| {item['catalog_name']} | {item['code']} | {_display_real_values(item)} | "
                f"{_display_key_parameter_result(item)} |"
            )
        if name in normalized["subsystem_summaries"]:
            system_prose = normalized["subsystem_summaries"][name]
            lines.extend(
                [
                    "",
                    " ".join(
                        system_prose[key]
                        for key in (
                            "status_summary",
                            "operational_performance",
                            "continuing_attention",
                        )
                    ),
                ]
            )
        lines.append("")

    lines.extend(
        [
            (
                "> **数据口径**：关键参数表唯一数据源为 `spacecraft_key_parameters_v1.items`。"
                f"缺失项：{missing_text}；未评价项数：{int(summary.get('unassessed_count') or 0)}；"
                f"解码待核验项：{warning_text}；不可追溯未展示项：{untraceable_text}。"
                "无权威判据但有有效观测值的条目按正常参与整星和分系统汇总，"
                "末列展示观测状态值／分布；无数据、空白值、解码不确定或分布不一致仍为未评价。"
            ),
            "",
            "---",
            "",
            "## 三、关注建议",
            "",
        ]
    )
    lines.extend(
        f"{index}. {recommendation}"
        for index, recommendation in enumerate(normalized["recommendations"], start=1)
    )
    markdown = "\n".join(lines).rstrip() + "\n"
    if _FORBIDDEN_TEXT_RE.search(markdown):
        raise ReportContractError("渲染结果包含模板占位符、NAN 或通用分系统标题")
    return markdown


def _section_body(markdown: str, heading: str, next_heading: str | None) -> str:
    marker = f"## {heading}\n"
    try:
        start = markdown.index(marker) + len(marker)
    except ValueError as exc:
        raise ReportContractError(f"旧渲染结果缺少章节: {heading}") from exc
    end = markdown.index(f"## {next_heading}\n", start) if next_heading else len(markdown)
    return markdown[start:end].strip()


def _table_rows(section: str) -> str:
    lines = section.splitlines()
    if len(lines) < 2 or not lines[0].startswith("|") or not lines[1].startswith("|"):
        raise ReportContractError("旧渲染结果缺少预期表头")
    return "\n".join(lines[2:]).strip()


def _split_subsystem_blocks(key_sections: str) -> dict[str, str]:
    """将 key_parameter_sections 按 ### 分系统名拆分为独立子节字典。"""
    blocks: dict[str, str] = {}
    current_name = ""
    current_lines: list[str] = []

    for line in key_sections.split("\n"):
        if line.startswith("### "):
            if current_name:
                blocks[current_name] = "\n".join(current_lines)
            current_name = line[4:].strip()
            current_lines = [line]
        elif current_name:
            current_lines.append(line)

    if current_name:
        blocks[current_name] = "\n".join(current_lines)

    return blocks


def build_spacecraft_status_slots(
    context: dict[str, Any],
    prose: dict[str, Any],
    *,
    generated_at: datetime | None = None,
) -> dict[str, str]:
    """Build every delivery-template slot directly from validated contracts."""

    normalized = validate_prose(context, prose)
    generated_at = generated_at or datetime.now()
    request = context["request"]
    requested = request.get("requested_time_range") or {}
    status = context["status"]
    actual = status.get("actual_data_range") or {}
    overall = status.get("overall") or {}
    key_parameters = context["key_parameters"]
    summary = key_parameters.get("summary") or {}
    items = key_parameters.get("items") or []
    key_sample_count = int(status.get("data_quality", {}).get("data_length") or 0)
    total_sample_count = sum(int(item.get("valid_sample_count") or 0) for item in items)

    system_names: list[str] = []
    for item in items:
        catalog_system = str(item.get("catalog_system") or "未归类")
        if catalog_system not in system_names:
            system_names.append(catalog_system)
    unregistered = set(system_names) - set(_REGISTERED_SUBSYSTEMS)
    if unregistered:
        raise ReportContractError(
            f"上游数据包含未注册的分系统: {', '.join(sorted(unregistered))}。"
            f"已注册分系统: {', '.join(_REGISTERED_SUBSYSTEMS)}"
        )
    items_by_system = {
        name: [
            item
            for item in items
            if str(item.get("catalog_system") or "未归类") == name
        ]
        for name in system_names
    }

    overview_rows = "\n".join(
        [
            (
                f"| 卫星名称 | {request.get('satellite') or '未提供'} | 整星状态 | "
                f"{_overall_qualitative_lamp(context['overall_qualitative'])} "
                f"{context['overall_qualitative']} |"
            ),
            (
                "| 评估类型 | 整星状态评估 | 报告生成时间 | "
                f"{generated_at.strftime('%Y-%m-%d %H:%M:%S')} |"
            ),
            (
                "| 评估周期 | "
                f"{_display_time(_time_value(requested, 'start'))} ～ "
                f"{_display_time(_time_value(requested, 'end'))} | 实际数据覆盖 | "
                f"{_display_time(_time_value(actual, 'start'))} ～ "
                f"{_display_time(_time_value(actual, 'end'))} |"
            ),
            (
                "| 样本总数量 / 关键遥测样本量 | "
                f"{total_sample_count} 条 / {key_sample_count} 条 | "
                "实际遥测指标 / 关键遥测指标 | "
                f"{int(overall.get('metric_count') or 0)} / "
                f"{int(summary.get('expected_count') or 0)} |"
            ),
        ]
    )
    subsystem_summary_rows = "\n".join(
        "| " + " | ".join((name, *_subsystem_key_summary(items_by_system[name]))) + " |"
        for name in system_names
    )
    detail_slots: dict[str, str] = {
        f"subsystem_detail_{name}": "" for name in _REGISTERED_SUBSYSTEMS
    }
    for name in system_names:
        system_items = items_by_system[name]
        section_index = _REGISTERED_SUBSYSTEMS.index(name) + 1
        detail_lines = [
            f"### 2.{section_index} {name}",
            "",
            "| 参数名称 | 遥测代号 | 遥测定义 | 取值分布 | 正常比例 |",
            "|:---|:---|:---|:---|:---|",
        ]
        if not system_items:
            detail_lines.append("| 无可追溯关键遥测 | — | 无 | — | - |")
        for item in system_items:
            definition = TELEMETRY_DEFINITIONS.get(str(item.get("code") or ""), "无")
            detail_lines.append(
                f"| {item['catalog_name']} | {item['code']} | "
                f"{_escape_markdown_table_value(definition)} | "
                f"{_display_key_parameter_distribution(item)} | "
                f"{_display_evaluable_normal_ratio(item)} |"
            )
        system_prose = normalized["subsystem_summaries"].get(name)
        if system_prose:
            detail_lines.extend(
                [
                    "",
                    "**状态描述**："
                    + " ".join(
                        system_prose[key]
                        for key in (
                            "status_summary",
                            "operational_performance",
                            "continuing_attention",
                        )
                    ),
                ]
            )
        detail_slots[f"subsystem_detail_{name}"] = "\n".join(detail_lines)

    return {
        "report_title": "整星状态概览报告",
        "overview_rows": overview_rows,
        "overall_description": f"**状态描述**：{normalized['overall_summary']}",
        "subsystem_summary_rows": subsystem_summary_rows,
        "key_parameter_sections": "",
        **detail_slots,
        "recommendation_rows": "\n".join(
            f"{index}. {recommendation}"
            for index, recommendation in enumerate(normalized["recommendations"], start=1)
        ),
        "conclusion_card": f"{_overall_qualitative_lamp(context['overall_qualitative'])} 整星状态为 **{context['overall_qualitative']}**。",
    }


def render_spacecraft_status_report(
    context: dict[str, Any],
    prose: dict[str, Any],
    *,
    generated_at: datetime | None = None,
) -> str:
    """Render the final delivery from an output-only presentation template."""

    slots = build_spacecraft_status_slots(context, prose, generated_at=generated_at)
    markdown = render_presentation(load_presentation("whole_spacecraft_status"), slots)
    if _FORBIDDEN_TEXT_RE.search(markdown):
        raise ReportContractError("渲染结果包含模板占位符、NAN 或通用分系统标题")
    return markdown


def load_json_contract(path: str | Path, label: str) -> dict[str, Any]:
    source = Path(path)
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReportContractError(f"无法读取{label}: {source}") from exc
    return _require_object(value, label)


def write_json_atomic(
    path: str | Path, payload: dict[str, Any], *, allow_overwrite: bool = False
) -> Path:
    destination = Path(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not allow_overwrite:
        raise ReportContractError(f"拒绝覆盖已有产物: {destination}")
    staged = destination.parent / f".{destination.name}.tmp"
    if staged.exists():
        raise ReportContractError(f"临时产物已存在: {staged}")
    try:
        staged.write_text(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        if staged.stat().st_size == 0:
            raise ReportContractError(f"JSON 产物为空: {destination}")
        _commit_new_file(staged, destination)
    finally:
        staged.unlink(missing_ok=True)
    return destination


def _commit_new_file(staged: Path, destination: Path) -> None:
    """Atomically publish a complete file without ever replacing a destination."""

    try:
        os.link(staged, destination)
    except FileExistsError as exc:
        raise ReportContractError(f"拒绝覆盖已有产物: {destination}") from exc
    staged.unlink()


def archive_spacecraft_status_report(
    *,
    context_path: str | Path,
    prose_path: str | Path,
    output_dir: str | Path,
    run_id: str,
    generated_at: datetime | None = None,
    pdf_converter: Callable[[str | Path, str | Path], Path] = convert_md_to_pdf,
) -> dict[str, str]:
    if not _RUN_ID_RE.fullmatch(run_id):
        raise ReportContractError("run_id 必须使用 YYYYMMDD_HHMMSS")
    generated_at = generated_at or datetime.now()
    context = load_json_contract(context_path, "报告上下文")
    prose = load_json_contract(prose_path, "报告文案")
    markdown = render_spacecraft_status_report(context, prose, generated_at=generated_at)

    output_root = Path(output_dir).resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    report_path = output_root / f"整星状态概览报告_{run_id}.md"
    pdf_path = output_root / f"诊断报告_{generated_at.strftime('%Y-%m-%d_%H%M%S')}.pdf"
    for path in (report_path, pdf_path):
        if path.exists():
            raise ReportContractError(f"拒绝覆盖已有历史产物: {path}")
    staged = output_root / f".{report_path.name}.tmp"
    staged_pdf = output_root / f".{pdf_path.name}.tmp"
    for path in (staged, staged_pdf):
        if path.exists():
            raise ReportContractError(f"临时产物已存在: {path}")
    report_published = False
    pdf_published = False
    try:
        staged.write_text(markdown, encoding="utf-8")
        if staged.stat().st_size == 0:
            raise ReportContractError("Markdown 渲染结果为空")
        _commit_new_file(staged, report_path)
        report_published = True
        converted = Path(pdf_converter(report_path, staged_pdf)).resolve()
        if converted != staged_pdf or not staged_pdf.is_file() or staged_pdf.stat().st_size == 0:
            raise ReportContractError("PDF 未按约定生成或为空")
        _commit_new_file(staged_pdf, pdf_path)
        pdf_published = True
    except Exception:
        staged.unlink(missing_ok=True)
        staged_pdf.unlink(missing_ok=True)
        if report_published:
            report_path.unlink(missing_ok=True)
        if pdf_published:
            pdf_path.unlink(missing_ok=True)
        raise
    return {"report_path": str(report_path), "pdf_path": str(pdf_path)}
