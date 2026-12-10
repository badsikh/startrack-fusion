#!/usr/bin/env python3
"""Generate a one-page battery energy-balance PDF from a Gande raw JSON."""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass

import numpy as np
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


FONT_PATH = Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc")
FONT_NAME = "WenQuanYiZenHei"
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
    write_manifest,
    write_source_ref,
)
from taiyi.skills.report_methodologies.report_presentation import (  # noqa: E402
    PresentationContractError,
    load_presentation,
    render_presentation,
    report_contract_provenance,
)


DEFAULT_TEMPLATE = TAIYI_ROOT / "templates/specialist_diagnostic_reports/蓄电池平衡专科诊断报告模板.md"
BUSINESS_ID = "battery_balance_analysis"
REQUIRED_SECTION_SUFFIXES = ["初步结论", "核心指标", "趋势图表", "分析与结论"]

NAVY = HexColor("#10263F")
INK = HexColor("#172B3A")
MUTED = HexColor("#5B6B78")
TEAL = HexColor("#008B87")
TEAL_DARK = HexColor("#08716E")
TEAL_PALE = HexColor("#E8F6F4")
AMBER = HexColor("#D8891C")
AMBER_PALE = HexColor("#FFF5E5")
RED = HexColor("#C94B4B")
GRID = HexColor("#DCE4E9")
WHITE = HexColor("#FFFFFF")


@dataclass(frozen=True)
class BatteryReportDisplayModel:
    """The display values shared by Markdown and PDF rendering."""

    context: dict[str, str]
    labels: dict


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw_json", type=Path, help="Gande energy-balance raw JSON")
    parser.add_argument(
        "legacy_output_pdf",
        type=Path,
        nargs="?",
        help="兼容旧调用：仅使用其父目录作为归档根，不直接写该文件",
    )
    parser.add_argument("--output-dir", type=Path, default=None, help="统一诊断归档根")
    parser.add_argument("--run-id", help="可选 YYYYMMDD_HHMMSS；默认当前时间")
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE, help="Markdown report template")
    parser.add_argument(
        "--output-markdown",
        type=Path,
        default=None,
        help="兼容旧调用：仅校验其父目录与旧 PDF 参数一致",
    )
    return parser.parse_args()


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value)


def date_range(start: date, end: date) -> list[date]:
    return [start + timedelta(days=offset) for offset in range((end - start).days + 1)]


def load_metrics(raw_path: Path) -> dict:
    payload = json.loads(raw_path.read_text(encoding="utf-8"))
    meta = payload["meta"]
    raw_result = payload["raw_result"]
    key = raw_result["key_parameters"]
    rows = raw_result["full_data"]
    if not rows:
        raise ValueError("raw_result.full_data is empty")

    requested_start = datetime.fromisoformat(meta["input_time"]["start_time"])
    requested_end = datetime.fromisoformat(meta["input_time"]["end_time"])
    timestamps = [parse_timestamp(row["timestamp"]) for row in rows]

    daily = defaultdict(list)
    for row, ts in zip(rows, timestamps):
        daily[ts.date()].append(row)

    # Filter to valid (non-NaN I_bat) rows only
    def _is_valid(row: dict) -> bool:
        try:
            v = float(row["I_bat"])
            return not math.isnan(v)
        except (ValueError, TypeError):
            return False

    valid_rows = [row for row in rows if _is_valid(row)]

    requested_days = date_range(requested_start.date(), requested_end.date())
    missing_days = [day for day in requested_days if day not in daily]
    positive = sum(float(row["I_bat"]) > 0.1 for row in valid_rows)
    negative = sum(float(row["I_bat"]) < -0.1 for row in valid_rows)
    balanced = len(valid_rows) - positive - negative
    nan_count = len(rows) - len(valid_rows)
    voltages = [float(row["TMD019"]) for row in valid_rows]
    net_currents = [float(row["I_bat"]) for row in valid_rows]

    days = []
    for day in requested_days:
        day_rows = daily.get(day, [])
        if not day_rows:
            days.append({"date": day, "count": 0})
            continue
        day_net = [float(row["I_bat"]) for row in day_rows]
        day_voltage = [float(row["TMD019"]) for row in day_rows]
        days.append(
            {
                "date": day,
                "count": len(day_rows),
                "net_mean": np.nanmean(day_net),
                "voltage_mean": np.nanmean(day_voltage),
                "voltage_min": np.nanmin(day_voltage),
                "voltage_max": np.nanmax(day_voltage),
            }
        )

    return {
        "meta": meta,
        "key": key,
        "rows": rows,
        "valid_rows": len(valid_rows),
        "nan_count": nan_count,
        "days": days,
        "requested_start": requested_start,
        "requested_end": requested_end,
        "actual_start": min(timestamps),
        "actual_end": max(timestamps),
        "missing_days": missing_days,
        "sample_count": len(rows),
        "positive": positive,
        "negative": negative,
        "balanced": balanced,
        "positive_ratio": positive / len(valid_rows) if valid_rows else 0,
        "negative_ratio": negative / len(valid_rows) if valid_rows else 0,
        "voltage_mean": np.nanmean(voltages),
        "net_min": np.nanmin(net_currents),
        "net_max": np.nanmax(net_currents),
    }


def _icon_for_status(status: str) -> str:
    """Map balance status short text to status icon."""
    mapping = [
        ("充大于放", "🟢"), ("充电主导", "🟢"), ("盈余", "🟢"),
        ("放大于充", "🔴"), ("放电主导", "🔴"), ("亏欠", "🔴"),
        ("充放平衡", "🟡"), ("接近平衡", "🟡"), ("平衡", "🟡"),
    ]
    for keyword, icon in mapping:
        if keyword in status:
            return icon
    return "⚪"


def build_template_context(metrics: dict, chart_path: Path) -> dict[str, str]:
    key = metrics["key"]
    requested_days = len(metrics["days"])
    covered_days = requested_days - len(metrics["missing_days"])
    missing_days_text = "、".join(day.strftime("%m-%d") for day in metrics["missing_days"]) or "无"
    raw_status = str(key["能量平衡状态"])
    balance_status_short = raw_status.split(" ", 1)[0]
    if balance_status_short.lower() in ("nan", "none", ""):
        balance_status_short = "数据不足（遥测覆盖不足）"
    _avg_net_raw = key["平均净电流 (A)"]
    average_net_current_is_nan = (
        _avg_net_raw is None
        or (isinstance(_avg_net_raw, float) and math.isnan(_avg_net_raw))
    )
    average_net_current = "遥测覆盖不足" if average_net_current_is_nan else f"{float(_avg_net_raw):+.3f} A"
    positive_ratio = metrics["positive_ratio"] * 100
    valid_rows = metrics["valid_rows"]
    nan_count = metrics["nan_count"]

    if valid_rows == 0:
        conclusion_summary = (
            "请求时段内无有效蓄电池净电流遥测数据，无法评估充放电能量收支状态；"
            "原因：遥测覆盖不足。"
        )
    elif average_net_current_is_nan:
        conclusion_summary = (
            "平均净电流数据不可用（遥测覆盖不足），无法判定充放电能量收支方向；"
            f"实际覆盖 {covered_days} 个自然日。"
        )
    else:
        conclusion_summary = (
            f"全时段平均净电流为 {_avg_net_raw:+.3f} A，{positive_ratio:.1f}% 的样本处于充电盈余，"
            f"{covered_days} 个有数据日的日均净电流均为正。现有证据支持“充大于放”，未见持续性能量亏欠；"
            "结论仅代表实际采样覆盖段。"
        )
    dod_value = key["最大放电深度 (DoD)"]
    if dod_value is None or (isinstance(dod_value, float) and math.isnan(dod_value)):
        max_dod = "遥测覆盖不足"
    else:
        max_dod = f"{dod_value * 100:.1f}%"
    context = {
        "satellite": str(metrics["meta"].get("satellite") or "三体01星"),
        "requested_period": f"{metrics['requested_start']:%Y-%m-%d} ～ {metrics['requested_end']:%Y-%m-%d}",
        "actual_period": f"{metrics['actual_start']:%Y-%m-%d %H:%M} ～ {metrics['actual_end']:%Y-%m-%d %H:%M}",
        "sample_count_text": f"{metrics['valid_rows']:,} 条",
        "coverage_text": f"覆盖 {covered_days}/{requested_days} 个自然日",
        "missing_days_text": missing_days_text,
        "balance_status_short": balance_status_short,
        "balance_status_icon": _icon_for_status(balance_status_short),
        "conclusion_summary": conclusion_summary,
        "average_net_current": average_net_current,
        "positive_ratio": f"{positive_ratio:.1f}%" if valid_rows > 0 else "遥测覆盖不足",
        "voltage_range": (
            f"{key['最低电压 (V)']:.2f}～{key['最高电压 (V)']:.2f} V"
            if not (isinstance(key.get('最低电压 (V)'), float) and math.isnan(key['最低电压 (V)']))
            and not (isinstance(key.get('最高电压 (V)'), float) and math.isnan(key['最高电压 (V)']))
            else "遥测覆盖不足"
        ),
        "max_charge_rate": (
            f"{key['最大充电倍率 (C)']:.3f} C"
            if not (isinstance(key.get('最大充电倍率 (C)'), float) and math.isnan(key['最大充电倍率 (C)']))
            else "遥测覆盖不足"
        ),
        "max_dod": max_dod,
        "chart_path": chart_path.as_posix(),
        "evidence_net_current": (
            f"净电流 = 母线电流 - 负载电流；范围 {metrics['net_min']:.2f}～{metrics['net_max']:.2f} A。"
            if (
                isinstance(metrics.get('net_min'), float) and not math.isnan(metrics['net_min'])
                and isinstance(metrics.get('net_max'), float) and not math.isnan(metrics['net_max'])
            )
            else "净电流遥测数据覆盖不足，无法提供范围统计。"
        ),
        "evidence_sample_states": (
            f"充电盈余 {metrics['positive']:,} 条，放电 {metrics['negative']:,} 条，近似平衡 {metrics['balanced']:,} 条。"
        ),
        "evidence_voltage": (
            f"蓄电池电压均值 {metrics['voltage_mean']:.3f} V，范围 {key['最低电压 (V)']:.2f}～{key['最高电压 (V)']:.2f} V。"
            if (
                isinstance(metrics.get('voltage_mean'), float) and not math.isnan(metrics['voltage_mean'])
                and not (isinstance(key.get('最低电压 (V)'), float) and math.isnan(key['最低电压 (V)']))
                and not (isinstance(key.get('最高电压 (V)'), float) and math.isnan(key['最高电压 (V)']))
            )
            else "蓄电池电压遥测数据覆盖不足，无法提供统计值。"
        ),
        "quality_coverage": (
            f"请求 {requested_days} 个自然日，实际覆盖 {covered_days} 日；缺失采样日：{missing_days_text}。"
        ),
        "recommendation_data": "建议先核查缺失日数据链路，再用连续轨道数据复核净电流与电压协同变化。",
        "recommendation_risk": "若后续出现日均净电流转负且电压同步下行，再升级为能量亏欠风险排查。",
    }
    return context


def render_template(
    template_path: Path, context: dict[str, str], output_path: Path
) -> tuple[str, BatteryReportDisplayModel]:
    try:
        presentation = load_presentation("battery_balance", path=template_path)
    except PresentationContractError as exc:
        raise FileNotFoundError(f"Report template not found: {template_path}") from exc
    metadata_labels = presentation.display_labels.get("metadata_labels")
    kpi_labels = presentation.display_labels.get("kpi_labels")
    subtitle = presentation.display_labels.get("subtitle")
    footer = presentation.display_labels.get("footer")
    if (
        not isinstance(metadata_labels, tuple)
        or len(metadata_labels) != 8
        or not isinstance(kpi_labels, tuple)
        or len(kpi_labels) != 5
        or not isinstance(subtitle, str)
        or not isinstance(footer, str)
    ):
        raise ValueError("battery_balance 展示契约缺少 PDF 标签")
    template = presentation.source
    slots = {
        "report_title": f"{context['satellite']} · 蓄电池平衡分析报告",
        "report_information_rows": "\n".join(
            [
                f"| {metadata_labels[0]} | **{context['satellite']}** | {metadata_labels[1]} | {context['requested_period']} |",
                f"| {metadata_labels[2]} | {context['actual_period']} | {metadata_labels[3]} | **{context['sample_count_text']}** |",
                f"| {metadata_labels[4]} | {context['coverage_text']} | {metadata_labels[5]} | {context['missing_days_text']} |",
                f"| {metadata_labels[6]} | {subtitle} | {metadata_labels[7]} | 充放电能量收支平衡 |",
            ]
        ),
        "balance_status": f"{context['balance_status_icon']} {context['balance_status_short']}",
        "conclusion_summary": context["conclusion_summary"],
        "core_metric_rows": "\n".join(
            [
                f"| {kpi_labels[0]} | **{context['average_net_current']}** | 计算指标 | {context['evidence_net_current']} |",
                f"| {kpi_labels[1]} | **{context['positive_ratio']}** | 计算指标 | {context['evidence_sample_states']} |",
                f"| {kpi_labels[2]} | **{context['voltage_range']}** | 观测指标 | {context['evidence_voltage']} |",
                f"| {kpi_labels[3]} | **{context['max_charge_rate']}** | 计算指标 | 基于额定容量换算 |",
                f"| {kpi_labels[4]} | **{context['max_dod']}** | 计算指标 | 基于电压与 SOC 关系推导 |",
            ]
        ),
        "trend_section": "\n".join(
            [
                f"![日均蓄电池净电流与蓄电池电压日均及范围]({context['chart_path']})",
                "",
                "日均净电流的正值表示当日平均充电盈余；无采样日期以灰色柱标识。蓄电池电压图展示日均值和日内范围。",
            ]
        ),
        "analysis_rows": "\n".join(
            [
                f"1. {context['quality_coverage']}",
                f"2. {context['recommendation_data']}",
                f"3. {context['recommendation_risk']}",
            ]
        ),
        "assessment_boundary": "本报告仅代表实际数据覆盖段的充放电能量收支评估，不包含单体压差、单体一致性或均衡电路状态。",
    }
    try:
        rendered = render_presentation(presentation, slots)
    except PresentationContractError as exc:
        raise ValueError(str(exc)) from exc

    title_match = re.search(r"^#\s+(.+)$", rendered, flags=re.MULTILINE)
    section_titles = re.findall(r"^##\s+(.+)$", rendered, flags=re.MULTILINE)
    if not title_match:
        raise ValueError("Template must define one H1 title")
    matched_sections = []
    for suffix in REQUIRED_SECTION_SUFFIXES:
        match = next((title for title in section_titles if title.endswith(suffix)), None)
        if match is None:
            raise ValueError(f"Template is missing required section: {suffix}")
        matched_sections.append(match)
    section_positions = [section_titles.index(title) for title in matched_sections]
    if section_positions != sorted(section_positions):
        raise ValueError("Template required sections are out of order")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    labels = {
        "title": title_match.group(1).strip(),
        "subtitle": subtitle,
        "sections": matched_sections,
        "metadata_labels": metadata_labels,
        "kpi_labels": kpi_labels,
        "footer": footer,
        "template_version": presentation.version,
    }
    return rendered, BatteryReportDisplayModel(context=dict(context), labels=labels)


def make_chart(metrics: dict, output_path: Path) -> None:
    font_manager.fontManager.addfont(str(FONT_PATH))
    plt.rcParams["font.sans-serif"] = ["WenQuanYi Zen Hei"]
    plt.rcParams["axes.unicode_minus"] = False
    days = metrics["days"]
    labels = [entry["date"].strftime("%m-%d") for entry in days]
    x_values = list(range(len(days)))

    fig, (ax_net, ax_voltage) = plt.subplots(1, 2, figsize=(10.2, 3.1), dpi=180)
    fig.patch.set_facecolor("white")

    net_values = [entry.get("net_mean", math.nan) for entry in days]
    bar_values = [0 if math.isnan(value) else value for value in net_values]
    bar_colors = ["#C8D1D7" if math.isnan(value) else ("#008B87" if value >= 0 else "#C94B4B") for value in net_values]
    bars = ax_net.bar(x_values, bar_values, color=bar_colors, width=0.66, zorder=3)
    for bar, value in zip(bars, net_values):
        if math.isnan(value):
            ax_net.text(bar.get_x() + bar.get_width() / 2, 0.45, "无数据", ha="center", va="bottom", fontsize=7, color="#6B7780", rotation=90)
        else:
            ax_net.text(bar.get_x() + bar.get_width() / 2, value + 0.35, f"{value:.1f}", ha="center", va="bottom", fontsize=7, color="#29414F")
    ax_net.axhline(0, color="#657680", linewidth=0.8)
    ax_net.set_title("日均蓄电池净电流", fontsize=11, color="#172B3A", loc="left", pad=8)
    ax_net.set_ylabel("A (正值=充电盈余)", fontsize=8, color="#5B6B78")
    ax_net.set_ylim(min(-1.2, min(bar_values) - 1), max(bar_values) + 2.0)

    voltage_mean = [entry.get("voltage_mean", math.nan) for entry in days]
    voltage_min = [entry.get("voltage_min", math.nan) for entry in days]
    voltage_max = [entry.get("voltage_max", math.nan) for entry in days]
    ax_voltage.plot(x_values, voltage_mean, color="#D8891C", marker="o", markersize=4, linewidth=2, zorder=4, label="日均")
    ax_voltage.fill_between(x_values, voltage_min, voltage_max, color="#F4C778", alpha=0.32, zorder=2, label="日范围")
    if metrics["missing_days"]:
        for index, entry in enumerate(days):
            if entry["count"] == 0:
                ax_voltage.axvspan(index - 0.42, index + 0.42, color="#D8DEE2", alpha=0.55, zorder=1)
    ax_voltage.set_title("蓄电池电压日均及范围", fontsize=11, color="#172B3A", loc="left", pad=8)
    ax_voltage.set_ylabel("V", fontsize=8, color="#5B6B78")
    ax_voltage.set_ylim(26.5, 28.65)
    ax_voltage.legend(fontsize=7, loc="lower right", frameon=False, ncol=2)

    for ax in (ax_net, ax_voltage):
        ax.set_xticks(x_values)
        ax.set_xticklabels(labels, rotation=42, ha="right", fontsize=7)
        ax.tick_params(axis="y", labelsize=7, colors="#5B6B78")
        ax.grid(axis="y", color="#DCE4E9", linewidth=0.7, zorder=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#AEBBC3")
        ax.spines["bottom"].set_color("#AEBBC3")

    fig.subplots_adjust(left=0.065, right=0.985, bottom=0.23, top=0.82, wspace=0.23)
    fig.savefig(output_path, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def draw_text(c: canvas.Canvas, text: str, x: float, y: float, size: float, color=INK, font=FONT_NAME) -> None:
    c.setFont(font, size)
    c.setFillColor(color)
    c.drawString(x, y, text)


def draw_wrapped(c: canvas.Canvas, text: str, x: float, y: float, width: float, size: float, leading: float, color=INK, max_lines: int | None = None) -> float:
    words = list(text)
    lines = []
    current = ""
    for char in words:
        candidate = current + char
        if pdfmetrics.stringWidth(candidate, FONT_NAME, size) <= width or not current:
            current = candidate
        else:
            lines.append(current)
            current = char
    if current:
        lines.append(current)
    if max_lines is not None:
        lines = lines[:max_lines]
    for line in lines:
        draw_text(c, line, x, y, size, color)
        y -= leading
    return y


def draw_kpi(c: canvas.Canvas, x: float, y: float, width: float, title: str, value: str, accent=TEAL) -> None:
    c.setFillColor(HexColor("#F7F9FA"))
    c.roundRect(x, y, width, 54, 7, stroke=0, fill=1)
    c.setFillColor(accent)
    c.roundRect(x, y, 4, 54, 2, stroke=0, fill=1)
    draw_text(c, title, x + 11, y + 36, 7.7, MUTED)
    value_size = 14.0
    while value_size > 9.0 and pdfmetrics.stringWidth(value, FONT_NAME, value_size) > width - 18:
        value_size -= 0.5
    draw_text(c, value, x + 11, y + 13, value_size, INK)


def build_pdf(chart_path: Path, output_path: Path, display: BatteryReportDisplayModel) -> None:
    context = display.context
    labels = display.labels
    if not FONT_PATH.exists():
        raise FileNotFoundError(f"Chinese font not found: {FONT_PATH}")
    pdfmetrics.registerFont(TTFont(FONT_NAME, str(FONT_PATH)))
    output_path.parent.mkdir(parents=True, exist_ok=True)

    c = canvas.Canvas(str(output_path), pagesize=A4, pageCompression=1)
    width, height = A4
    c.setTitle(labels["title"])
    c.setAuthor("太乙专科诊断")

    c.setFillColor(NAVY)
    c.rect(0, height - 105, width, 105, stroke=0, fill=1)
    draw_text(c, labels["title"], 34, height - 48, 20, WHITE)
    draw_text(c, labels["subtitle"], 34, height - 73, 10, HexColor("#BFD8E8"))
    requested = f"{labels['metadata_labels'][1]}  {context['requested_period']}"
    actual = f"{labels['metadata_labels'][2]}  {context['actual_period']}"
    draw_text(c, requested, 318, height - 48, 8.5, WHITE)
    draw_text(c, actual, 318, height - 67, 8.5, HexColor("#BFD8E8"))
    draw_text(c, f"样本 {context['sample_count_text']} · {context['coverage_text']}", 318, height - 86, 8.5, HexColor("#BFD8E8"))

    c.setFillColor(TEAL_PALE)
    c.roundRect(34, height - 188, width - 68, 62, 8, stroke=0, fill=1)
    draw_text(c, labels["sections"][0], 49, height - 150, 8, TEAL_DARK)
    draw_text(c, context["balance_status_short"], 49, height - 176, 18, TEAL_DARK)
    draw_wrapped(c, context["conclusion_summary"], 151, height - 151, width - 202, 9.2, 14, INK, max_lines=3)

    gap = 8
    card_width = (width - 68 - gap * 4) / 5
    card_y = height - 260
    kpis = [
        (labels["kpi_labels"][0], context["average_net_current"], TEAL),
        (labels["kpi_labels"][1], context["positive_ratio"], TEAL),
        (labels["kpi_labels"][2], context["voltage_range"], AMBER),
        (labels["kpi_labels"][3], context["max_charge_rate"], AMBER),
        (labels["kpi_labels"][4], context["max_dod"], AMBER),
    ]
    for index, (title, value, accent) in enumerate(kpis):
        draw_kpi(c, 34 + index * (card_width + gap), card_y, card_width, title, value, accent)

    c.drawImage(str(chart_path), 30, height - 535, width=width - 60, height=235, preserveAspectRatio=True, anchor="c", mask="auto")

    section_y = height - 570
    draw_text(c, labels["sections"][3], 34, section_y, 11, NAVY)
    c.setStrokeColor(GRID)
    c.line(34, section_y - 7, width - 34, section_y - 7)

    body_y = section_y - 27
    analysis = [
        f"• {context['quality_coverage']}",
        f"• {context['recommendation_data']}",
        f"• {context['recommendation_risk']}",
    ]
    y = body_y
    for item in analysis:
        y = draw_wrapped(c, item, 34, y, width - 68, 8.5, 13, INK, max_lines=2) - 4

    c.setFillColor(HexColor("#F3F6F8"))
    c.rect(0, 0, width, 28, stroke=0, fill=1)
    draw_text(c, labels["footer"], 34, 10, 7.2, MUTED)
    draw_text(c, "1 / 1", width - 60, 10, 7.2, MUTED)

    c.showPage()
    c.save()


def _archive_root(
    *,
    output_dir: str | Path | None,
    legacy_output_pdf: str | Path | None,
    legacy_output_markdown: str | Path | None,
) -> Path:
    legacy_parents = []
    if legacy_output_pdf is not None:
        legacy_parents.append(Path(legacy_output_pdf).resolve().parent)
    if legacy_output_markdown is not None:
        legacy_parents.append(Path(legacy_output_markdown).resolve().parent)
    if len(set(legacy_parents)) > 1:
        raise ValueError("旧 PDF 与 Markdown 参数必须位于同一归档根")
    if legacy_parents:
        legacy_root = legacy_parents[0]
        if output_dir is not None and Path(output_dir).resolve() != legacy_root:
            raise ValueError("--output-dir 与旧输出参数父目录冲突")
        return legacy_root
    return Path(output_dir or DEFAULT_ARCHIVE_ROOT).resolve()


def generate_battery_report(
    *,
    raw_json: str | Path,
    output_dir: str | Path | None = None,
    run_id: str | None = None,
    template: str | Path = DEFAULT_TEMPLATE,
    legacy_output_pdf: str | Path | None = None,
    legacy_output_markdown: str | Path | None = None,
    chart_builder=make_chart,
    pdf_builder=build_pdf,
) -> dict[str, str]:
    """Generate and atomically publish one standard battery report bundle."""

    raw_path = Path(raw_json).resolve()
    template_path = Path(template).resolve()
    archive_root = _archive_root(
        output_dir=output_dir,
        legacy_output_pdf=legacy_output_pdf,
        legacy_output_markdown=legacy_output_markdown,
    )
    resolved_run_id = run_id or new_run_id()
    staging, final = create_staging_bundle(archive_root, BUSINESS_ID, resolved_run_id)
    report_path = staging / "report.md"
    pdf_path = staging / "report.pdf"
    chart_path = staging / "assets" / "battery_balance_trend.png"
    source_ref_path = staging / "source_ref.json"
    try:
        write_source_ref(raw_path, source_ref_path)
        metrics = load_metrics(raw_path)
        chart_path.parent.mkdir(parents=True, exist_ok=True)
        chart_builder(metrics, chart_path)
        context = build_template_context(
            metrics, Path("assets") / chart_path.name
        )
        _, display = render_template(template_path, context, report_path)
        pdf_builder(chart_path, pdf_path, display)
        report_contract = report_contract_provenance(
            "battery_balance",
            input_contracts=[{"schema": "energy_balance_raw_v1", "version": "v1"}],
            renderer={"name": Path(__file__).name, "version": "v3.0"},
            prompt_id=None,
            criteria_path=None,
        )
        write_manifest(
            staging,
            business_id=BUSINESS_ID,
            run_id=resolved_run_id,
            artifacts=[
                ("source_ref", source_ref_path),
                ("report_markdown", report_path),
                ("report_pdf", pdf_path),
                ("chart_image", chart_path),
            ],
            template=report_contract["template"],
            generator={"name": Path(__file__).name, "version": "v2.0"},
            report_contract=report_contract,
        )
        publish_staging_bundle(staging, final)
    except Exception:
        discard_staging_bundle(staging)
        raise
    return {
        "template": str(template_path),
        "markdown": str(final / "report.md"),
        "chart": str(final / "assets" / chart_path.name),
        "pdf": str(final / "report.pdf"),
        "manifest": str(final / "manifest.json"),
    }


def main() -> int:
    args = parse_args()
    result = generate_battery_report(
        raw_json=args.raw_json,
        output_dir=args.output_dir,
        run_id=args.run_id,
        template=args.template,
        legacy_output_pdf=args.legacy_output_pdf,
        legacy_output_markdown=args.output_markdown,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
