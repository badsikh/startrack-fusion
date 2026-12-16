#!/usr/bin/env python3
"""Generate a restricted solar-array degradation evidence report bundle."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib import font_manager


SKILL_ROOT = Path(__file__).resolve().parents[1]
TAIYI_ROOT = Path(__file__).resolve().parents[3]
PACKAGE_PARENT = TAIYI_ROOT.parent
if str(PACKAGE_PARENT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_PARENT))

from taiyi.skills.report_methodologies.artifact_storage import (  # noqa: E402
    DEFAULT_ARCHIVE_ROOT,
    create_staging_bundle,
    discard_staging_bundle,
    new_run_id,
    publish_staging_bundle,
    sha256_file,
    write_manifest,
    write_source_ref,
)
from taiyi.skills.report_methodologies.report_presentation import (  # noqa: E402
    PresentationContractError,
    load_presentation,
    render_presentation,
    report_contract_provenance,
)


BUSINESS_ID = "solar_degradation_assessment"
BUSINESS_NAME = "太阳翼输出衰降评估"
TEMPLATE_ID = "solar_degradation_limited"
TEMPLATE_VERSION = "v1.2"
GENERATOR_VERSION = "v1.2.1"
RAW_CONTRACT_VERSION = "solar_degradation_limited_raw_v1"
REPORT_CONTRACT_VERSION = "solar_degradation_limited_report_v1_2"
DEFAULT_TEMPLATE = SKILL_ROOT / "templates" / "report.md"
RAW_SCHEMA = SKILL_ROOT / "contracts" / "raw_contract.schema.json"
REPORT_CONTRACT = SKILL_ROOT / "contracts" / "report_contract.yaml"
BEIJING = ZoneInfo("Asia/Shanghai")
CHART_ROLES = frozenset(
    {
        "candidate_parameter_evidence_chart",
        "candidate_daily_distribution_chart",
    }
)
REQUIRED_ARTIFACT_ROLES = frozenset({"source_ref", "report_markdown"}) | CHART_ROLES
EXPECTED_IMAGE_REFERENCES = (
    ("候选事件参数与筛选证据", "assets/candidate_parameter_evidence.png"),
    ("候选证据按日分布", "assets/candidate_daily_distribution.png"),
)
FONT_FAMILY_CANDIDATES = (
    "WenQuanYi Zen Hei",
    "Noto Sans CJK SC",
    "Noto Sans CJK TC",
    "Noto Sans CJK JP",
    "Source Han Sans SC",
    "SimHei",
    "Microsoft YaHei",
)
QUALITY_COUNT_FIELDS = (
    "匹配文件数",
    "原始总行数",
    "合并时间点数",
    "对齐后行数",
    "完整数值行数",
    "工况候选数",
    "有效证据点数",
)
EVIDENCE_NUMBER_FIELDS = (
    "原始候选判据电流_A",
    "滤波电流判据_A",
    "母线电压_V",
    "帆板太阳夹角_deg",
)


class RawContractError(ValueError):
    """The Gande raw does not satisfy the frozen restricted Q12 contract."""


@dataclass(frozen=True)
class CandidateEvidence:
    observed_at: datetime
    raw_current_a: float | None
    filtered_current_a: float | None
    bus_voltage_v: float | None
    sun_angle_deg: float | None
    result: str
    rejection_reasons: tuple[str, ...]


@dataclass(frozen=True)
class SolarLimitedModel:
    satellite: str
    requested_start: datetime
    requested_end: datetime
    actual_start: datetime
    actual_end: datetime
    candidate_count: int
    effective_count: int
    alignment_summary: str
    quality_counts: tuple[tuple[str, int], ...]
    exclusion_counts: tuple[tuple[str, int], ...]
    candidate_rules: tuple[tuple[str, str], ...]
    filter_rules: tuple[tuple[str, str], ...]
    evidence: tuple[CandidateEvidence, ...]

    @property
    def rejected_count(self) -> int:
        return sum(item.result == "拒绝" for item in self.evidence)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_json", type=Path, help="Gande Q12 raw JSON path")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_ARCHIVE_ROOT)
    parser.add_argument("--run-id")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    return parser.parse_args()


def _required_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RawContractError(f"{path} 必须是对象")
    return value


def _required_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise RawContractError(f"{path} 必须是数组")
    return value


def _required_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RawContractError(f"{path} 必须是非空字符串")
    return value.strip()


def _nonnegative_integer(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RawContractError(f"{path} 必须是非负整数")
    return value


def _optional_finite_number(value: Any, path: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RawContractError(f"{path} 必须是有限数值或 null")
    number = float(value)
    if not math.isfinite(number):
        raise RawContractError(f"{path} 必须是有限数值或 null")
    return number


def _parse_time(value: Any, path: str, *, naive_timezone: ZoneInfo) -> datetime:
    text = _required_text(value, path)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RawContractError(f"{path} 不是有效 ISO 时间") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=naive_timezone)
    return parsed.astimezone(BEIJING)


def _validate_count_tree(value: Any, path: str) -> int:
    mapping = _required_mapping(value, path)
    total = 0
    for key, item in mapping.items():
        key_text = _required_text(key, f"{path} 键")
        item_path = f"{path}.{key_text}"
        if isinstance(item, Mapping):
            total += _validate_count_tree(item, item_path)
        else:
            total += _nonnegative_integer(item, item_path)
    return total


def _safe_scalar(value: Any, path: str) -> str:
    if value is None:
        return "未提供"
    if isinstance(value, bool):
        raise RawContractError(f"{path} 不允许布尔值")
    if isinstance(value, (int, float)):
        number = _optional_finite_number(value, path)
        assert number is not None
        return _format_number(number)
    if isinstance(value, str) and value.strip():
        return value.strip()
    raise RawContractError(f"{path} 必须是非空文本、有限数值或 null")


def _flatten_rules(value: Any, path: str, prefix: str = "") -> tuple[tuple[str, str], ...]:
    mapping = _required_mapping(value, path)
    if not mapping:
        raise RawContractError(f"{path} 不能为空")
    rows: list[tuple[str, str]] = []
    for key, item in mapping.items():
        key_text = _required_text(key, f"{path} 键")
        label = f"{prefix}.{key_text}" if prefix else key_text
        if isinstance(item, Mapping):
            rows.extend(_flatten_rules(item, f"{path}.{key_text}", label))
        else:
            rows.append((label, _safe_scalar(item, f"{path}.{key_text}")))
    return tuple(rows)


def _raise_upstream_error(container: Mapping[str, Any], path: str) -> None:
    if "错误" not in container:
        return
    error = container["错误"]
    if error is None or error == "":
        return
    raise RawContractError(f"上游执行失败（{path}.错误）")


def validate_payload(payload: Any) -> SolarLimitedModel:
    root = _required_mapping(payload, "root")
    meta = _required_mapping(root.get("meta"), "meta")
    if _required_text(meta.get("task_id"), "meta.task_id") != "Q12":
        raise RawContractError("meta.task_id 不是 Q12")
    if (
        _required_text(meta.get("diagnosis_function"), "meta.diagnosis_function")
        != "solar_array_degradation_assessment"
    ):
        raise RawContractError("meta.diagnosis_function 不是 solar_array_degradation_assessment")

    satellite = _required_text(meta.get("satellite"), "meta.satellite")
    input_time = _required_mapping(meta.get("input_time"), "meta.input_time")
    requested_start = _parse_time(
        input_time.get("start_time"), "meta.input_time.start_time", naive_timezone=BEIJING
    )
    requested_end = _parse_time(
        input_time.get("end_time"), "meta.input_time.end_time", naive_timezone=BEIJING
    )
    if requested_end < requested_start:
        raise RawContractError("请求结束时间早于开始时间")

    data_time = _required_mapping(meta.get("data_time"), "meta.data_time")
    actual_start = _parse_time(
        data_time.get("开始时间"), "meta.data_time.开始时间", naive_timezone=BEIJING
    )
    actual_end = _parse_time(
        data_time.get("结束时间"), "meta.data_time.结束时间", naive_timezone=BEIJING
    )
    if actual_end < actual_start:
        raise RawContractError("数据覆盖结束时间早于开始时间")

    raw_result = _required_mapping(root.get("raw_result"), "raw_result")
    key_parameters = _required_mapping(
        raw_result.get("key_parameters"), "raw_result.key_parameters"
    )
    _raise_upstream_error(key_parameters, "raw_result.key_parameters")
    if key_parameters.get("相对平均衰降率", object()) is not None:
        raise RawContractError("相对平均衰降率必须为 null")

    quality = _required_mapping(
        key_parameters.get("数据质量"), "raw_result.key_parameters.数据质量"
    )
    quality_counts = tuple(
        (
            field,
            _nonnegative_integer(
                quality.get(field), f"raw_result.key_parameters.数据质量.{field}"
            ),
        )
        for field in QUALITY_COUNT_FIELDS
    )
    count_map = dict(quality_counts)
    candidate_count = count_map["工况候选数"]
    effective_count = count_map["有效证据点数"]
    if effective_count >= 2:
        raise RawContractError("首版受限态不接受两个及以上有效证据点")
    alignment_summary = _required_text(
        quality.get("对齐策略摘要"), "raw_result.key_parameters.数据质量.对齐策略摘要"
    )
    exclusions = _required_mapping(
        quality.get("筛除原因计数"), "raw_result.key_parameters.数据质量.筛除原因计数"
    )
    exclusion_counts = tuple(
        (
            _required_text(key, "筛除原因计数键"),
            _validate_count_tree(value, f"筛除原因计数.{key}")
            if isinstance(value, Mapping)
            else _nonnegative_integer(value, f"筛除原因计数.{key}"),
        )
        for key, value in exclusions.items()
    )
    candidate_rules = _flatten_rules(
        quality.get("候选事件"), "raw_result.key_parameters.数据质量.候选事件"
    )
    filter_rules = _flatten_rules(
        quality.get("有效证据筛选"), "raw_result.key_parameters.数据质量.有效证据筛选"
    )

    full_data = _required_mapping(raw_result.get("full_data"), "raw_result.full_data")
    effective_details = _required_list(
        full_data.get("太阳阵衰降评估数据"),
        "raw_result.full_data.太阳阵衰降评估数据",
    )
    if len(effective_details) != effective_count:
        raise RawContractError("有效证据点数与太阳阵衰降评估数据长度不一致")
    evidence_items = _required_list(
        full_data.get("候选事件证据"), "raw_result.full_data.候选事件证据"
    )
    if len(evidence_items) != candidate_count:
        raise RawContractError("工况候选数与候选事件证据长度不一致")

    evidence: list[CandidateEvidence] = []
    observed_reasons: Counter[str] = Counter()
    for index, raw_item in enumerate(evidence_items):
        path = f"raw_result.full_data.候选事件证据[{index}]"
        item = _required_mapping(raw_item, path)
        observed_at = _parse_time(item.get("时间"), f"{path}.时间", naive_timezone=BEIJING)
        numbers = {
            field: _optional_finite_number(item.get(field), f"{path}.{field}")
            for field in EVIDENCE_NUMBER_FIELDS
        }
        result = _required_text(item.get("筛选结果"), f"{path}.筛选结果")
        if result not in {"有效", "拒绝"}:
            raise RawContractError(f"{path}.筛选结果 只能是有效或拒绝")
        reason_values = _required_list(item.get("拒绝原因"), f"{path}.拒绝原因")
        reasons = tuple(
            _required_text(value, f"{path}.拒绝原因[{reason_index}]")
            for reason_index, value in enumerate(reason_values)
        )
        if len(set(reasons)) != len(reasons):
            raise RawContractError(f"{path}.拒绝原因不能重复")
        if result == "拒绝" and not reasons:
            raise RawContractError(f"{path} 为拒绝时必须提供拒绝原因")
        if result == "有效" and reasons:
            raise RawContractError(f"{path} 为有效时拒绝原因必须为空")
        if result == "有效" and any(value is None for value in numbers.values()):
            raise RawContractError(f"{path} 为有效时证据数值不得为 null")
        observed_reasons.update(reasons)
        evidence.append(
            CandidateEvidence(
                observed_at=observed_at,
                raw_current_a=numbers["原始候选判据电流_A"],
                filtered_current_a=numbers["滤波电流判据_A"],
                bus_voltage_v=numbers["母线电压_V"],
                sun_angle_deg=numbers["帆板太阳夹角_deg"],
                result=result,
                rejection_reasons=reasons,
            )
        )

    observed_effective = sum(item.result == "有效" for item in evidence)
    if observed_effective != effective_count:
        raise RawContractError("有效证据点数与候选事件筛选结果不一致")
    rejection_counts = _required_mapping(
        quality.get("候选拒绝原因计数"),
        "raw_result.key_parameters.数据质量.候选拒绝原因计数",
    )
    declared_reasons = Counter(
        {
            _required_text(key, "候选拒绝原因计数键"): _nonnegative_integer(
                value, f"候选拒绝原因计数.{key}"
            )
            for key, value in rejection_counts.items()
        }
    )
    if declared_reasons != observed_reasons:
        raise RawContractError("候选拒绝原因计数与候选事件证据不一致")

    return SolarLimitedModel(
        satellite=satellite,
        requested_start=requested_start,
        requested_end=requested_end,
        actual_start=actual_start,
        actual_end=actual_end,
        candidate_count=candidate_count,
        effective_count=effective_count,
        alignment_summary=alignment_summary,
        quality_counts=quality_counts,
        exclusion_counts=exclusion_counts,
        candidate_rules=candidate_rules,
        filter_rules=filter_rules,
        evidence=tuple(sorted(evidence, key=lambda item: item.observed_at)),
    )


def _reject_json_constant(value: str) -> None:
    raise RawContractError(f"raw JSON 包含非有限常量: {value}")


def load_model(raw_path: str | Path) -> SolarLimitedModel:
    path = Path(raw_path)
    try:
        with path.open("r", encoding="utf-8") as source:
            payload = json.load(source, parse_constant=_reject_json_constant)
    except OSError as exc:
        raise RawContractError(f"无法读取 raw JSON: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RawContractError(f"raw JSON 格式错误: {path}") from exc
    return validate_payload(payload)


def _format_number(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _format_optional(value: float | None, unit: str) -> str:
    if value is None:
        return "不适用"
    return f"{_format_number(value)} {unit}"


def _format_time(value: datetime) -> str:
    return value.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _period(start: datetime, end: datetime) -> str:
    return f"{_format_time(start)} ～ {_format_time(end)}"


def _escape_table(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _rule_rows(rows: tuple[tuple[str, str], ...]) -> str:
    return "\n".join(
        f"| {_escape_table(label)} | {_escape_table(value)} |" for label, value in rows
    )


def _quality_count(model: SolarLimitedModel, label: str) -> int:
    return dict(model.quality_counts)[label]


def _format_percentage(numerator: int, denominator: int) -> str:
    if denominator == 0:
        return "不适用"
    return f"{numerator / denominator * 100:.1f}%"


def _numeric_range(
    model: SolarLimitedModel, attribute: str, unit: str
) -> str:
    values = [
        value
        for item in model.evidence
        if (value := getattr(item, attribute)) is not None
    ]
    if not values:
        return "不适用"
    return f"{_format_number(min(values))}～{_format_number(max(values))} {unit}"


def _rejection_counts(model: SolarLimitedModel) -> Counter[str]:
    return Counter(
        reason
        for item in model.evidence
        for reason in item.rejection_reasons
    )


def _primary_reasons(counts: Counter[str]) -> tuple[str, ...]:
    if not counts:
        return ()
    maximum = max(counts.values())
    return tuple(sorted(reason for reason, count in counts.items() if count == maximum))


def _reason_summary(counts: Counter[str]) -> str:
    if not counts:
        return "| 无拒绝原因 | 0 |"
    return "\n".join(
        f"| {_escape_table(reason)} | {count} |"
        for reason, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    )


def _daily_evidence_summary(
    model: SolarLimitedModel,
) -> tuple[tuple[str, int, int, int, str], ...]:
    by_day: dict[str, list[CandidateEvidence]] = {}
    for item in model.evidence:
        day = item.observed_at.astimezone(BEIJING).date().isoformat()
        by_day.setdefault(day, []).append(item)

    rows: list[tuple[str, int, int, int, str]] = []
    for day, items in sorted(by_day.items()):
        effective = sum(item.result == "有效" for item in items)
        rejected = sum(item.result == "拒绝" for item in items)
        reasons = Counter(
            reason for item in items for reason in item.rejection_reasons
        )
        primary = "；".join(_primary_reasons(reasons)) or "不适用"
        rows.append((day, len(items), effective, rejected, primary))
    return tuple(rows)


def _daily_evidence_rows(model: SolarLimitedModel) -> str:
    summaries = _daily_evidence_summary(model)
    if not summaries:
        return "| 无候选证据 | 不适用 | 不适用 | 不适用 | 不适用 |"
    rows = [
        f"| {day} | {candidate} | {effective} | {rejected} | {_escape_table(primary)} |"
        for day, candidate, effective, rejected, primary in summaries
    ]
    return "\n".join(rows)


def _discover_chinese_font() -> tuple[Path, str] | None:
    available: dict[str, Path] = {}
    for value in sorted(set(font_manager.findSystemFonts())):
        path = Path(value)
        if not path.is_file():
            continue
        try:
            family = font_manager.FontProperties(fname=str(path)).get_name()
        except (OSError, RuntimeError):
            continue
        available.setdefault(family, path)

    for family in FONT_FAMILY_CANDIDATES:
        if path := available.get(family):
            return path, family
    return None


def _configure_chinese_font() -> None:
    discovered = _discover_chinese_font()
    if discovered is None:
        raise FileNotFoundError("未找到可用中文字体，无法生成中文图表")
    path, family = discovered
    font_manager.fontManager.addfont(str(path))
    plt.rcParams["font.sans-serif"] = [family]
    plt.rcParams["axes.unicode_minus"] = False


def _style_axis(axis: Any) -> None:
    axis.grid(axis="y", color="#dce4e9", linewidth=0.7, zorder=0)
    axis.spines[["top", "right"]].set_visible(False)


def _empty_chart(axis: Any) -> None:
    axis.text(
        0.5,
        0.5,
        "无候选证据",
        ha="center",
        va="center",
        color="#5b6b78",
        transform=axis.transAxes,
    )
    axis.set_xticks([])
    axis.set_yticks([])
    axis.spines[:].set_visible(False)


def _rule_number(model: SolarLimitedModel, label: str) -> float | None:
    value = dict(model.filter_rules).get(label)
    if value is None:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _scatter_by_result(
    axis: Any,
    model: SolarLimitedModel,
    attribute: str,
    *,
    marker: str,
    label: str,
    hollow: bool = False,
) -> None:
    colors = {"有效": "#008b87", "拒绝": "#c94b4b"}
    for result in ("有效", "拒绝"):
        points = [
            item
            for item in model.evidence
            if item.result == result and getattr(item, attribute) is not None
        ]
        if not points:
            continue
        kwargs: dict[str, Any] = {
            "marker": marker,
            "label": f"{label}·{result}",
            "zorder": 3,
        }
        if hollow:
            kwargs.update(facecolors="none", edgecolors=colors[result], linewidths=1.2)
        else:
            kwargs.update(color=colors[result])
        axis.scatter(
            [item.observed_at for item in points],
            [getattr(item, attribute) for item in points],
            **kwargs,
        )


def _build_parameter_evidence_chart(
    model: SolarLimitedModel, output_path: Path
) -> None:
    fig, axes = plt.subplots(3, 1, figsize=(8.2, 7.0), dpi=180, sharex=True)
    if not model.evidence:
        for axis in axes:
            _empty_chart(axis)
        fig.suptitle("候选事件参数与筛选证据", x=0.06, ha="left", color="#10263f")
    else:
        current_axis, voltage_axis, angle_axis = axes
        _scatter_by_result(
            current_axis,
            model,
            "raw_current_a",
            marker="o",
            label="原始电流",
            hollow=True,
        )
        _scatter_by_result(
            current_axis,
            model,
            "filtered_current_a",
            marker="x",
            label="滤波电流",
        )
        filtered_limit = _rule_number(model, "滤波电流下限_A")
        if filtered_limit is not None:
            current_axis.axhline(
                filtered_limit,
                color="#d8891c",
                linestyle="--",
                linewidth=1.0,
                label="当前滤波电流下限",
            )
        current_axis.set_ylabel("电流（A）")
        current_axis.legend(frameon=False, fontsize=7, ncol=3, loc="best")

        _scatter_by_result(
            voltage_axis,
            model,
            "bus_voltage_v",
            marker="o",
            label="母线电压",
        )
        voltage_limit = _rule_number(model, "母线电压下限_V")
        if voltage_limit is not None:
            voltage_axis.axhline(
                voltage_limit,
                color="#d8891c",
                linestyle="--",
                linewidth=1.0,
                label="当前母线电压下限",
            )
        voltage_axis.set_ylabel("母线电压（V）")
        voltage_axis.legend(frameon=False, fontsize=7, ncol=2, loc="best")

        _scatter_by_result(
            angle_axis,
            model,
            "sun_angle_deg",
            marker="o",
            label="帆板太阳夹角",
        )
        angle_baseline = _rule_number(model, "帆板太阳夹角基准_deg")
        angle_error = _rule_number(model, "帆板太阳夹角最大偏差_deg")
        if angle_baseline is not None and angle_error is not None:
            angle_axis.axhspan(
                angle_baseline - angle_error,
                angle_baseline + angle_error,
                color="#8da9b8",
                alpha=0.2,
                label="当前夹角筛选范围",
            )
            angle_axis.axhline(
                angle_baseline,
                color="#8da9b8",
                linestyle="--",
                linewidth=1.0,
            )
        angle_axis.set_ylabel("夹角（°）")
        angle_axis.legend(frameon=False, fontsize=7, ncol=2, loc="best")
        angle_axis.xaxis.set_major_formatter(
            mdates.DateFormatter("%m-%d\n%H:%M", tz=BEIJING)
        )
        angle_axis.set_xlabel("候选事件时间（北京时间）")
        for axis in axes:
            _style_axis(axis)
        fig.suptitle("候选事件参数与筛选证据", x=0.06, ha="left", color="#10263f")

    fig.text(
        0.01,
        0.012,
        "参考线仅表示当前筛选参数，尚未获得领域批准；散点不代表连续衰降趋势。",
        fontsize=7,
        color="#5b6b78",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 0.98))
    fig.savefig(output_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def _build_daily_distribution_chart(
    model: SolarLimitedModel, output_path: Path
) -> None:
    fig, axis = plt.subplots(figsize=(8.2, 4.5), dpi=180)
    summaries = _daily_evidence_summary(model)
    if not summaries:
        _empty_chart(axis)
    else:
        labels = [item[0] for item in summaries]
        effective = [item[2] for item in summaries]
        rejected = [item[3] for item in summaries]
        x_values = list(range(len(labels)))
        axis.bar(
            x_values,
            effective,
            color="#008b87",
            label="有效证据",
            zorder=2,
        )
        axis.bar(
            x_values,
            rejected,
            bottom=effective,
            color="#c94b4b",
            label="被拒绝候选",
            zorder=2,
        )
        axis.set_xticks(x_values, labels, rotation=30, ha="right")
        axis.set_ylabel("候选数量")
        axis.legend(frameon=False, ncol=2)
        for index, (_, candidate, _, _, _) in enumerate(summaries):
            axis.text(index, candidate + 0.05, str(candidate), ha="center", va="bottom")
        _style_axis(axis)
    axis.set_title("候选证据按日分布", loc="left", color="#10263f")
    fig.text(
        0.01,
        0.012,
        "仅汇总已有候选证据，不表示逐日数据覆盖或衰降趋势。",
        fontsize=7,
        color="#5b6b78",
    )
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(output_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def build_charts(model: SolarLimitedModel, assets_dir: Path) -> dict[str, Path]:
    _configure_chinese_font()
    assets_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "candidate_parameter_evidence_chart": assets_dir
        / "candidate_parameter_evidence.png",
        "candidate_daily_distribution_chart": assets_dir
        / "candidate_daily_distribution.png",
    }
    _build_parameter_evidence_chart(
        model, paths["candidate_parameter_evidence_chart"]
    )
    _build_daily_distribution_chart(
        model, paths["candidate_daily_distribution_chart"]
    )
    return paths


def _limited_conclusion(
    model: SolarLimitedModel, primary_reasons: tuple[str, ...]
) -> str:
    prefix = "数据已完成读取、对齐和候选筛选。"
    if model.candidate_count == 0:
        return (
            prefix
            + "请求窗口内未发现满足当前事件语义的候选；有效证据点为 0。"
            "当前有效证据少于 2 个，证据不足，无法计算相对平均衰降率，"
            "也不能据此判断太阳翼输出衰降趋势。"
        )
    if model.effective_count == 1:
        return (
            prefix
            + f"请求窗口内识别到 {model.candidate_count} 个候选事件，其中存在 1 个单点有效证据、"
            f"{model.rejected_count} 个候选被拒绝；仍少于计算相对指标所需的 2 个有效点。"
            "当前有效证据少于 2 个，因此无法计算相对平均衰降率或判断趋势，"
            "也不能据此成立太阳翼输出衰降结论。"
        )

    primary = "；".join(primary_reasons) or "未形成有效证据"
    return (
        prefix
        + f"请求窗口内识别到 {model.candidate_count} 个候选事件，0 个通过当前有效证据筛选、"
        f"{model.rejected_count} 个被拒绝。主要阻断项为“{primary}”。"
        "当前有效证据少于 2 个，没有形成有效衰降证据，无法计算相对平均衰降率或判断趋势；"
        "候选事件仅用于说明筛选过程，不代表已经发生太阳翼输出衰降。"
    )


def _review_recommendations(
    model: SolarLimitedModel, rejection_counts: Counter[str]
) -> str:
    recommendations: list[str] = []
    if any("帆板太阳夹角" in reason for reason in rejection_counts):
        recommendations.append(
            "优先确认帆板太阳夹角的坐标系、法线定义、基准角和允许误差，再复核相关候选。"
        )

    exclusions = dict(model.exclusion_counts)
    missing_items = [
        label
        for label in ("对齐缺失", "必需字段缺失")
        if exclusions.get(label, 0) > 0
    ]
    if missing_items:
        recommendations.append(
            "复核必需遥测的采样覆盖与时间对齐；当前记录中存在"
            + "、".join(missing_items)
            + "。"
        )
    if model.candidate_count == 0:
        recommendations.append(
            "补充包含完整低电流持续、恢复和稳定等待过程的观测窗口。"
        )
    elif model.effective_count < 2:
        recommendations.append(
            "在相关判据获得领域批准后，使用更长且工况可比的观测窗口复核。"
        )

    return "\n".join(f"- {item}" for item in recommendations)


def _report_slots(model: SolarLimitedModel) -> dict[str, str]:
    rejection_counts = _rejection_counts(model)
    primary_reasons = _primary_reasons(rejection_counts)
    if model.candidate_count == 0:
        evidence_rows = "| 无候选证据 | 不适用 | 不适用 | 不适用 | 不适用 | 不适用 | 不适用 |"
    else:
        evidence_rows = "\n".join(
            "| "
            + " | ".join(
                (
                    _escape_table(_format_time(item.observed_at)),
                    _format_optional(item.raw_current_a, "A"),
                    _format_optional(item.filtered_current_a, "A"),
                    _format_optional(item.bus_voltage_v, "V"),
                    _format_optional(item.sun_angle_deg, "°"),
                    _escape_table(item.result),
                    _escape_table("；".join(item.rejection_reasons) or "无"),
                )
            )
            + " |"
            for item in model.evidence
        )

    quality_rows = [
        f"| {_escape_table(label)} | {value} |" for label, value in model.quality_counts
    ]
    quality_rows.extend(
        f"| 筛除：{_escape_table(label)} | {value} |"
        for label, value in model.exclusion_counts
    )
    quality_rows.append(f"| 对齐策略 | {_escape_table(model.alignment_summary)} |")

    aligned_count = _quality_count(model, "对齐后行数")
    complete_count = _quality_count(model, "完整数值行数")
    primary_reason_text = "；".join(primary_reasons) or "不适用"
    core_metric_rows = "\n".join(
        (
            f"| 匹配文件数 | {_quality_count(model, '匹配文件数')} | raw 数据质量计数 |",
            f"| 完整对齐记录 | {complete_count} | 必需字段均为有效数值的对齐记录 |",
            f"| 对齐完整率 | {_format_percentage(complete_count, aligned_count)} | 完整数值行数 / 对齐后行数 |",
            f"| 候选事件数 | {model.candidate_count} | 满足当前候选事件语义的记录 |",
            f"| 有效证据数 | {model.effective_count} | 通过当前筛选的候选 |",
            f"| 被拒绝候选数 | {model.rejected_count} | 未通过当前筛选的候选 |",
            f"| 候选拒绝率 | {_format_percentage(model.rejected_count, model.candidate_count)} | 被拒绝候选数 / 候选事件数 |",
            f"| 主要拒绝原因 | {_escape_table(primary_reason_text)} | 最高拒绝计数；并列时全部列出 |",
            f"| 原始候选电流范围 | {_numeric_range(model, 'raw_current_a', 'A')} | 候选观测范围，不代表性能趋势 |",
            f"| 滤波判据电流范围 | {_numeric_range(model, 'filtered_current_a', 'A')} | 候选观测范围，不代表性能趋势 |",
            f"| 母线电压范围 | {_numeric_range(model, 'bus_voltage_v', 'V')} | 候选观测范围，不代表性能趋势 |",
            f"| 帆板太阳夹角范围 | {_numeric_range(model, 'sun_angle_deg', '°')} | 候选观测范围，不代表性能趋势 |",
        )
    )

    boundary_rows = "\n".join(
        (
            "- 当前帆板坐标系、法线定义和角度阈值尚未获得领域批准。",
            "- 当前字段不包含已确认的太阳翼温度，未执行太阳翼温度补偿。",
            "- 日地距离修正和入射角归一化公式尚未获得领域批准。",
            "- 相对平均衰降率的正式公式、适用窗口和状态阈值尚未获得领域批准。",
            "- 本报告不提供健康等级、年化衰降、趋势方向、剩余寿命或能源预算影响结论。",
        )
    )
    return {
        "report_title": f"{model.satellite} · 太阳翼输出衰降评估报告（证据受限）",
        "report_information_rows": "\n".join(
            (
                f"| 卫星 | {_escape_table(model.satellite)} |",
                f"| 请求时间 | {_escape_table(_period(model.requested_start, model.requested_end))} |",
                f"| 实际数据覆盖 | {_escape_table(_period(model.actual_start, model.actual_end))} |",
                "| 报告状态 | 证据受限 |",
                "| 评估语义 | 候选证据筛选与证据边界，不是正式衰降诊断 |",
            )
        ),
        "limited_conclusion": _limited_conclusion(model, primary_reasons),
        "core_metric_rows": core_metric_rows,
        "rejection_reason_rows": _reason_summary(rejection_counts),
        "daily_evidence_rows": _daily_evidence_rows(model),
        "evidence_rows": evidence_rows,
        "quality_rows": "\n".join(quality_rows),
        "candidate_rule_rows": _rule_rows(model.candidate_rules),
        "filter_rule_rows": _rule_rows(model.filter_rules),
        "boundary_rows": boundary_rows,
        "review_recommendation_rows": _review_recommendations(model, rejection_counts),
    }


def render_report(
    model: SolarLimitedModel, template_path: Path, output_path: Path
) -> dict[str, str]:
    try:
        presentation = load_presentation(
            TEMPLATE_ID,
            path=template_path,
            version=TEMPLATE_VERSION,
        )
        rendered = render_presentation(presentation, _report_slots(model))
    except PresentationContractError as exc:
        raise ValueError(str(exc)) from exc
    if re.search(r"Q\d{2}", rendered):
        raise ValueError("最终报告包含内部任务编号")
    if re.search(r"(?<![\w.])/(?:[^/\s|]+/)+[^/\s|]+", rendered):
        raise ValueError("最终报告包含绝对路径")
    image_references = tuple(
        re.findall(r"!\[([^\]]*)\]\(([^)]*)\)", rendered)
    )
    if image_references != EXPECTED_IMAGE_REFERENCES:
        raise ValueError("最终报告图片引用不符合 allow-list")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    return {
        "id": presentation.template_id,
        "version": presentation.version,
        "sha256": presentation.sha256,
    }


def generate_report(
    *,
    raw_json: str | Path,
    output_dir: str | Path = DEFAULT_ARCHIVE_ROOT,
    run_id: str | None = None,
    template: str | Path = DEFAULT_TEMPLATE,
    chart_builder: Callable[[SolarLimitedModel, Path], dict[str, Path]] = build_charts,
) -> dict[str, str]:
    raw_path = Path(raw_json).resolve()
    template_path = Path(template).resolve()
    resolved_run_id = run_id or new_run_id()
    staging, final = create_staging_bundle(
        output_dir,
        BUSINESS_ID,
        resolved_run_id,
        business_name=BUSINESS_NAME,
    )
    try:
        source_ref = write_source_ref(raw_path, staging / "source_ref.json")
        model = load_model(raw_path)
        chart_paths = chart_builder(model, staging / "assets")
        if set(chart_paths) != CHART_ROLES:
            raise ValueError("图表生成器返回的产物角色不完整")
        markdown_path = staging / "report.md"
        template_identity = render_report(model, template_path, markdown_path)
        report_contract = report_contract_provenance(
            TEMPLATE_ID,
            template_path=template_path,
            template_version=TEMPLATE_VERSION,
            input_contracts=[
                {
                    "schema": RAW_CONTRACT_VERSION,
                    "version": "v1",
                    "sha256": sha256_file(RAW_SCHEMA),
                }
            ],
            renderer={"name": Path(__file__).name, "version": GENERATOR_VERSION},
            prompt_id=None,
            criteria_path=None,
        )
        report_contract["output_contract"] = {
            "schema": REPORT_CONTRACT_VERSION,
            "sha256": sha256_file(REPORT_CONTRACT),
        }
        artifacts = [
            ("source_ref", source_ref),
            ("report_markdown", markdown_path),
        ] + [(role, path) for role, path in chart_paths.items()]
        write_manifest(
            staging,
            business_id=BUSINESS_ID,
            business_name=BUSINESS_NAME,
            run_id=resolved_run_id,
            artifacts=artifacts,
            template=template_identity,
            generator={"name": Path(__file__).name, "version": GENERATOR_VERSION},
            report_contract=report_contract,
            required_roles=REQUIRED_ARTIFACT_ROLES,
            metadata={
                "timezone": "Asia/Shanghai",
                "report_state": "evidence_limited",
                "requested_period": _period(model.requested_start, model.requested_end),
                "actual_period": _period(model.actual_start, model.actual_end),
                "candidate_count": model.candidate_count,
                "effective_count": model.effective_count,
                "rejected_count": model.rejected_count,
                "metric_available": False,
            },
        )
        publish_staging_bundle(staging, final)
    except Exception:
        discard_staging_bundle(staging)
        raise
    return {
        "markdown": str(final / "report.md"),
        "manifest": str(final / "manifest.json"),
        "candidate_parameter_evidence_chart": str(
            final / "assets" / "candidate_parameter_evidence.png"
        ),
        "candidate_daily_distribution_chart": str(
            final / "assets" / "candidate_daily_distribution.png"
        ),
    }


def main() -> int:
    args = parse_args()
    result = generate_report(
        raw_json=args.raw_json,
        output_dir=args.output_dir,
        run_id=args.run_id,
        template=args.template,
    )
    print(f"REPORT_ARTIFACT: {result['markdown']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
