#!/usr/bin/env python3
"""Generate the Taiyi battery condition and lifetime-evidence report bundle."""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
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


BUSINESS_ID = "battery_aging_assessment"
BUSINESS_NAME = "蓄电池工况与寿命评估"
TEMPLATE_ID = "battery_aging"
TEMPLATE_VERSION = "v1.1"
GENERATOR_VERSION = "v1.2"
RAW_CONTRACT_VERSION = "battery_aging_raw_v1"
REPORT_CONTRACT_VERSION = "battery_aging_report_v1_1"
DEFAULT_TEMPLATE = SKILL_ROOT / "templates" / "report.md"
RAW_SCHEMA = SKILL_ROOT / "contracts" / "raw_contract.schema.json"
REPORT_CONTRACT = SKILL_ROOT / "contracts" / "report_contract.yaml"
BEIJING = ZoneInfo("Asia/Shanghai")
FONT_PATH = Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")
DETAIL_COLUMNS = (
    "id",
    "时间范围",
    "容量增量指标_实际",
    "容量增量指标_理论",
    "放电容量_Ah",
    "电压降_V",
    "载荷状态",
    "起始电压_V",
    "结束电压_V",
    "持续时间_min",
)
REQUIRED_ARTIFACT_ROLES = frozenset(
    {
        "source_ref",
        "report_markdown",
        "condition_duration_capacity_chart",
        "voltage_evidence_chart",
        "incremental_capacity_chart",
    }
)


class RawContractError(ValueError):
    """The Gande aggregate raw does not satisfy the frozen Q11 contract."""


@dataclass(frozen=True)
class Condition:
    condition_id: int
    start: datetime
    end: datetime
    actual_ic: float
    theoretical_ic: float
    discharged_ah: float
    fitted_drop_v: float
    load_state: str
    start_voltage_v: float
    end_voltage_v: float
    duration_min: float

    @property
    def endpoint_drop_v(self) -> float:
        return self.start_voltage_v - self.end_voltage_v

    @property
    def theoretical_applicable(self) -> bool:
        return self.theoretical_ic > 0

    @property
    def endpoint_consistent(self) -> bool:
        return self.endpoint_drop_v > 0


@dataclass(frozen=True)
class BatteryAgingModel:
    satellite: str
    requested_start: datetime
    requested_end: datetime
    actual_start: datetime
    actual_end: datetime
    candidate_count: int
    effective_count: int
    conditions: tuple[Condition, ...]

    @property
    def ic_warning_count(self) -> int:
        return sum(
            not item.theoretical_applicable or not item.endpoint_consistent
            for item in self.conditions
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_json", type=Path, help="Gande Q11 aggregate raw JSON")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_ARCHIVE_ROOT)
    parser.add_argument("--run-id", help="YYYYMMDD_HHMMSS; defaults to local current time")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    return parser.parse_args()


def _required_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise RawContractError(f"{path} 必须是对象")
    return value


def _required_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RawContractError(f"{path} 必须是非空字符串")
    return value.strip()


def _finite_number(value: Any, path: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RawContractError(f"{path} 必须是数值")
    number = float(value)
    if not math.isfinite(number):
        raise RawContractError(f"{path} 必须是有限数值")
    return number


def _nonnegative_integer(value: Any, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RawContractError(f"{path} 必须是非负整数")
    return value


def _as_utc(value: str, path: str) -> datetime:
    normalized = _required_text(value, path).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise RawContractError(f"{path} 不是有效时间") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_beijing_request_time(value: str, path: str) -> datetime:
    normalized = _required_text(value, path).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise RawContractError(f"{path} 不是有效时间") from exc
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=BEIJING)
    return parsed.astimezone(BEIJING)


def _condition_range(value: str, path: str) -> tuple[datetime, datetime]:
    parts = value.replace("～", "~").split("~")
    if len(parts) != 2:
        raise RawContractError(f"{path} 必须包含一个起止分隔符")
    start = _as_utc(parts[0], path + ".start")
    end = _as_utc(parts[1], path + ".end")
    if end < start:
        raise RawContractError(f"{path} 结束时间早于开始时间")
    return start.astimezone(BEIJING), end.astimezone(BEIJING)


def _raise_upstream_error(container: Mapping[str, Any], path: str) -> None:
    for key in ("错误", "error", "ERROR"):
        value = container.get(key)
        if value not in (None, "", [], {}):
            raise RawContractError(f"{path}.{key} 表示上游执行失败")


def validate_payload(payload: Any) -> BatteryAgingModel:
    root = _required_mapping(payload, "root")
    _raise_upstream_error(root, "root")
    meta = _required_mapping(root.get("meta"), "meta")
    raw_result = _required_mapping(root.get("raw_result"), "raw_result")
    _raise_upstream_error(raw_result, "raw_result")
    key_parameters = _required_mapping(
        raw_result.get("key_parameters"), "raw_result.key_parameters"
    )
    _raise_upstream_error(key_parameters, "raw_result.key_parameters")
    full_data = _required_mapping(raw_result.get("full_data"), "raw_result.full_data")
    _raise_upstream_error(full_data, "raw_result.full_data")

    diagnosis_function = _required_text(
        meta.get("diagnosis_function"), "meta.diagnosis_function"
    )
    if diagnosis_function != BUSINESS_ID:
        raise RawContractError("meta.diagnosis_function 不是 battery_aging_assessment")

    input_time = _required_mapping(meta.get("input_time"), "meta.input_time")
    data_time = _required_mapping(meta.get("data_time"), "meta.data_time")
    requested_start = _as_beijing_request_time(
        input_time.get("start_time"), "meta.input_time.start_time"
    )
    requested_end = _as_beijing_request_time(
        input_time.get("end_time"), "meta.input_time.end_time"
    )
    actual_start = _as_utc(
        data_time.get("开始时间"), "meta.data_time.开始时间"
    ).astimezone(BEIJING)
    actual_end = _as_utc(
        data_time.get("结束时间"), "meta.data_time.结束时间"
    ).astimezone(BEIJING)
    if requested_end < requested_start or actual_end < actual_start:
        raise RawContractError("请求范围或实际数据覆盖的结束时间早于开始时间")

    statistics = _required_mapping(
        key_parameters.get("总体统计"), "raw_result.key_parameters.总体统计"
    )
    candidate_count = _nonnegative_integer(
        statistics.get("候选工况总数"), "总体统计.候选工况总数"
    )
    effective_count = _nonnegative_integer(
        statistics.get("有效工况总数"), "总体统计.有效工况总数"
    )
    compatibility_count = _nonnegative_integer(
        statistics.get("工况总数"), "总体统计.工况总数"
    )
    for field in ("平均容量增量", "最大压降", "最小容量增量"):
        _finite_number(statistics.get(field), f"总体统计.{field}")

    details = _required_mapping(
        full_data.get("工况分析结果"), "raw_result.full_data.工况分析结果"
    )
    columns: dict[str, list[Any]] = {}
    for name in DETAIL_COLUMNS:
        value = details.get(name)
        if not isinstance(value, list):
            raise RawContractError(f"工况分析结果.{name} 必须是数组")
        columns[name] = value
    lengths = {len(value) for value in columns.values()}
    if len(lengths) != 1:
        raise RawContractError("工况分析结果列长度不一致")
    detail_count = len(columns["id"])
    if effective_count != compatibility_count or effective_count != detail_count:
        raise RawContractError("有效工况总数、工况总数和明细数量不一致")
    if candidate_count < effective_count:
        raise RawContractError("候选工况总数不能小于有效工况总数")

    conditions = []
    for index in range(detail_count):
        prefix = f"工况分析结果[{index}]"
        condition_id = columns["id"][index]
        if isinstance(condition_id, bool) or not isinstance(condition_id, int):
            raise RawContractError(f"{prefix}.id 必须是整数")
        start, end = _condition_range(columns["时间范围"][index], prefix + ".时间范围")
        duration = _finite_number(columns["持续时间_min"][index], prefix + ".持续时间_min")
        fitted_drop = _finite_number(columns["电压降_V"][index], prefix + ".电压降_V")
        if duration < 0:
            raise RawContractError(f"{prefix}.持续时间_min 不能为负数")
        if fitted_drop <= 0:
            raise RawContractError(f"{prefix}.电压降_V 必须为正数")
        conditions.append(
            Condition(
                condition_id=condition_id,
                start=start,
                end=end,
                actual_ic=_finite_number(
                    columns["容量增量指标_实际"][index], prefix + ".容量增量指标_实际"
                ),
                theoretical_ic=_finite_number(
                    columns["容量增量指标_理论"][index], prefix + ".容量增量指标_理论"
                ),
                discharged_ah=_finite_number(
                    columns["放电容量_Ah"][index], prefix + ".放电容量_Ah"
                ),
                fitted_drop_v=fitted_drop,
                load_state=_required_text(columns["载荷状态"][index], prefix + ".载荷状态"),
                start_voltage_v=_finite_number(
                    columns["起始电压_V"][index], prefix + ".起始电压_V"
                ),
                end_voltage_v=_finite_number(
                    columns["结束电压_V"][index], prefix + ".结束电压_V"
                ),
                duration_min=duration,
            )
        )

    return BatteryAgingModel(
        satellite=_required_text(meta.get("satellite"), "meta.satellite"),
        requested_start=requested_start,
        requested_end=requested_end,
        actual_start=actual_start,
        actual_end=actual_end,
        candidate_count=candidate_count,
        effective_count=effective_count,
        conditions=tuple(conditions),
    )


def load_model(raw_path: str | Path) -> BatteryAgingModel:
    path = Path(raw_path).resolve()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise RawContractError(f"无法读取 raw JSON: {path}") from exc
    except json.JSONDecodeError as exc:
        raise RawContractError(f"raw JSON 格式无效: {path}") from exc
    return validate_payload(payload)


def _configure_chinese_font() -> None:
    if not FONT_PATH.is_file():
        raise FileNotFoundError(f"中文字体不存在: {FONT_PATH}")
    font_manager.fontManager.addfont(str(FONT_PATH))
    plt.rcParams["font.sans-serif"] = ["WenQuanYi Zen Hei"]
    plt.rcParams["axes.unicode_minus"] = False


def _condition_labels(model: BatteryAgingModel) -> list[str]:
    return [f"工况 {item.condition_id}" for item in model.conditions]


def _empty_axis(axis: Any) -> None:
    axis.text(0.5, 0.5, "无有效工况", ha="center", va="center", color="#5b6b78")
    axis.set_xticks([])
    axis.set_yticks([])


def build_charts(model: BatteryAgingModel, assets_dir: Path) -> dict[str, Path]:
    _configure_chinese_font()
    assets_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "condition_duration_capacity_chart": assets_dir / "condition_duration_capacity.png",
        "voltage_evidence_chart": assets_dir / "voltage_evidence.png",
        "incremental_capacity_chart": assets_dir / "incremental_capacity.png",
    }
    labels = _condition_labels(model)
    x_values = list(range(len(labels)))
    colors = ["#008b87", "#d8891c", "#477aa8", "#8a6d9f"]

    fig, (duration_axis, capacity_axis) = plt.subplots(2, 1, figsize=(8.2, 4.5), dpi=180, sharex=True)
    if model.conditions:
        duration_axis.bar(x_values, [item.duration_min for item in model.conditions], color=colors[: len(labels)])
        capacity_axis.bar(x_values, [item.discharged_ah for item in model.conditions], color=colors[: len(labels)])
        duration_axis.set_ylabel("持续时间（min）")
        capacity_axis.set_ylabel("放电容量（Ah）")
        capacity_axis.set_xticks(x_values, labels)
    else:
        _empty_axis(duration_axis)
        _empty_axis(capacity_axis)
    duration_axis.set_title("有效工况持续时间与放电容量", loc="left", color="#10263f")
    for axis in (duration_axis, capacity_axis):
        axis.grid(axis="y", color="#dce4e9", linewidth=0.7)
        axis.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(paths["condition_duration_capacity_chart"], bbox_inches="tight", facecolor="white")
    plt.close(fig)

    fig, (voltage_axis, drop_axis) = plt.subplots(2, 1, figsize=(8.2, 4.5), dpi=180, sharex=True)
    if model.conditions:
        width = 0.35
        voltage_axis.plot(x_values, [item.start_voltage_v for item in model.conditions], marker="o", label="起始电压", color="#008b87")
        voltage_axis.plot(x_values, [item.end_voltage_v for item in model.conditions], marker="o", label="结束电压", color="#d8891c")
        drop_axis.bar([x - width / 2 for x in x_values], [item.endpoint_drop_v for item in model.conditions], width=width, label="端点压差", color="#8da9b8")
        drop_axis.bar([x + width / 2 for x in x_values], [item.fitted_drop_v for item in model.conditions], width=width, label="拟合压降", color="#c94b4b")
        voltage_axis.set_ylabel("电压（V）")
        drop_axis.set_ylabel("压降（V）")
        drop_axis.set_xticks(x_values, labels)
        voltage_axis.legend(frameon=False, ncol=2, fontsize=8)
        drop_axis.legend(frameon=False, ncol=2, fontsize=8)
    else:
        _empty_axis(voltage_axis)
        _empty_axis(drop_axis)
    voltage_axis.set_title("起止电压与压降证据（字段分别展示）", loc="left", color="#10263f")
    for axis in (voltage_axis, drop_axis):
        axis.grid(axis="y", color="#dce4e9", linewidth=0.7)
        axis.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(paths["voltage_evidence_chart"], bbox_inches="tight", facecolor="white")
    plt.close(fig)

    fig, ic_axis = plt.subplots(figsize=(8.2, 4.35), dpi=180)
    if model.conditions:
        width = 0.35
        actual = [item.actual_ic if item.actual_ic > 0 else math.nan for item in model.conditions]
        theoretical = [item.theoretical_ic if item.theoretical_applicable else math.nan for item in model.conditions]
        ic_axis.bar([x - width / 2 for x in x_values], actual, width=width, label="实际 IC", color="#008b87")
        ic_axis.bar([x + width / 2 for x in x_values], theoretical, width=width, label="理论 IC", color="#d8891c")
        ic_axis.set_yscale("log")
        ic_axis.set_xticks(x_values, labels)
        ic_axis.set_ylabel("增量容量 IC 指标（Ah/V，对数轴）")
        ic_axis.legend(frameon=False, ncol=2)
        positive_values = [value for value in actual + theoretical if math.isfinite(value) and value > 0]
        marker_y = min(positive_values) * 0.75 if positive_values else 1.0
        for index, item in enumerate(model.conditions):
            if item.actual_ic <= 0:
                ic_axis.text(index - width / 2, marker_y, "非正值", ha="center", va="top", fontsize=8, color="#c94b4b")
            if not item.theoretical_applicable:
                ic_axis.text(index + width / 2, marker_y, "不适用", ha="center", va="top", fontsize=8, color="#c94b4b")
    else:
        _empty_axis(ic_axis)
    ic_axis.set_title("实际/理论增量容量 IC 指标（全部有效工况）", loc="left", color="#10263f")
    ic_axis.grid(axis="y", which="both", color="#dce4e9", linewidth=0.7)
    ic_axis.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(paths["incremental_capacity_chart"], bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return paths


def _period(start: datetime, end: datetime) -> str:
    return f"{start:%Y-%m-%d %H:%M:%S} ～ {end:%Y-%m-%d %H:%M:%S}"


def _report_slots(model: BatteryAgingModel) -> dict[str, str]:
    if model.conditions:
        maximum_drop = max(item.fitted_drop_v for item in model.conditions)
        maximum_ah = max(item.discharged_ah for item in model.conditions)
        durations = [item.duration_min for item in model.conditions]
        capacities = [item.discharged_ah for item in model.conditions]
        summary = (
            f"识别到 {model.candidate_count} 个候选工况，其中 {model.effective_count} 个具备正拟合压降并进入明细。"
            f"有效工况持续 {min(durations):.1f}～{max(durations):.1f} 分钟，放电容量为 "
            f"{min(capacities):.3f}～{max(capacities):.3f} Ah。"
        )
        if model.ic_warning_count:
            summary += f"其中 {model.ic_warning_count} 个工况存在 IC 适用性或端点证据限制，相关指标仅供复核。"
        max_drop_text = f"{maximum_drop:.3f} V"
        max_ah_text = f"{maximum_ah:.3f} Ah"
    else:
        summary = (
            f"识别到 {model.candidate_count} 个候选工况，但没有具备正拟合压降并进入明细的有效工况。"
            "当前数据仅能形成受限说明。"
        )
        max_drop_text = "不适用"
        max_ah_text = "不适用"

    condition_rows = []
    quality_rows = []
    for item in model.conditions:
        condition_rows.append(
            "| {id} | {start}～{end} | {duration:.1f} min | {ah:.3f} Ah | "
            "{start_v:.3f}/{end_v:.3f} V | {endpoint:.3f} V | {fitted:.3f} V |".format(
                id=item.condition_id,
                start=item.start.strftime("%m-%d %H:%M:%S"),
                end=item.end.strftime("%H:%M:%S"),
                duration=item.duration_min,
                ah=item.discharged_ah,
                start_v=item.start_voltage_v,
                end_v=item.end_voltage_v,
                endpoint=item.endpoint_drop_v,
                fitted=item.fitted_drop_v,
            )
        )
        theoretical = f"{item.theoretical_ic:.3f}" if item.theoretical_applicable else "不适用"
        comparable = "可比较" if item.theoretical_applicable else "不计算比值"
        consistency = "具备同向端点证据" if item.endpoint_consistent else "拟合趋势与端点证据不一致，需复核"
        quality_rows.append(
            f"| {item.condition_id} | {item.actual_ic:.3f} | {theoretical} | {comparable} | {consistency} |"
        )
    if not condition_rows:
        condition_rows.append("| - | 无有效工况 | - | - | - | - | - |")
        quality_rows.append("| - | 不适用 | 不适用 | 不计算比值 | 无有效工况 |")

    recommendations = [
        "1. 结合连续遥测复核工况边界，确保时间间断未被积分为放电容量。",
        "2. 对拟合压降较小或端点压差不为正的工况，复核原始电压序列和真实时间拟合。",
        "3. 核对理论 IC 曲线与当前倍率、载荷状态的适用范围；理论值不适用时不做比值判断。",
        "4. 当前聚合证据不足以建立定量寿命映射，后续结论需补充经标定的容量与老化模型。",
    ]
    return {
        "report_title": f"{model.satellite} · 蓄电池工况与寿命评估报告",
        "report_information_rows": "\n".join(
            [
                f"| 卫星名称 | **{model.satellite}** | 时区 | 北京时间（Asia/Shanghai） |",
                f"| 请求时间 | {_period(model.requested_start, model.requested_end)} | 实际数据覆盖 | {_period(model.actual_start, model.actual_end)} |",
                f"| 评估类型 | 工况与寿命相关证据评估 | 证据范围 | 甘德聚合工况明细 |",
            ]
        ),
        "conclusion_text": summary + " 当前数据可用于工况证据评估，尚不足以形成定量寿命结论。",
        "core_metric_rows": "\n".join(
            [
                f"| 候选工况数 | **{model.candidate_count}** | 连续性切分后的候选数量 |",
                f"| 有效工况数 | **{model.effective_count}** | 具备正拟合压降并进入明细 |",
                f"| 最大拟合压降 | **{max_drop_text}** | 不等同于起止电压端点压差 |",
                f"| 最大放电容量 | **{max_ah_text}** | 仅在单个有效工况内积分 |",
            ]
        ),
        "assessment_boundary": "本报告不提供 SOH、容量衰减率、内阻、循环次数、工作温度或剩余寿命的定量结论。",
        "condition_rows": "\n".join(condition_rows),
        "quality_rows": "\n".join(quality_rows),
        "recommendation_rows": "\n".join(recommendations),
    }


def render_report(model: BatteryAgingModel, template_path: Path, output_path: Path) -> dict[str, str]:
    try:
        presentation = load_presentation(
            TEMPLATE_ID,
            path=template_path,
            version=TEMPLATE_VERSION,
        )
        rendered = render_presentation(presentation, _report_slots(model))
    except PresentationContractError as exc:
        raise ValueError(str(exc)) from exc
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
    chart_builder: Callable[[BatteryAgingModel, Path], dict[str, Path]] = build_charts,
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
        expected_chart_roles = {
            "condition_duration_capacity_chart",
            "voltage_evidence_chart",
            "incremental_capacity_chart",
        }
        if set(chart_paths) != expected_chart_roles:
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
                "requested_period": _period(model.requested_start, model.requested_end),
                "actual_period": _period(model.actual_start, model.actual_end),
                "candidate_count": model.candidate_count,
                "effective_count": model.effective_count,
                "ic_applicability_warning_count": model.ic_warning_count,
            },
        )
        publish_staging_bundle(staging, final)
    except Exception:
        discard_staging_bundle(staging)
        raise
    return {
        "markdown": str(final / "report.md"),
        "manifest": str(final / "manifest.json"),
        "condition_duration_capacity_chart": str(final / "assets" / "condition_duration_capacity.png"),
        "voltage_evidence_chart": str(final / "assets" / "voltage_evidence.png"),
        "incremental_capacity_chart": str(final / "assets" / "incremental_capacity.png"),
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
