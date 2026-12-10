"""将结构化报告模型确定性渲染为用户可读 Markdown。"""

from __future__ import annotations

import math
import re
from typing import Iterable, Optional

from .confidence import coverage_definition
from .models import MetricAssessment, ReportModel, TelemetryMetric
from .report_presentation import load_presentation, render_presentation
from .subsystem_templates import (
    is_measurement_scope,
    is_router_scope,
    is_thermal_scope,
    measurement_template_parameters,
    router_template_parameters,
    thermal_template_parameters,
)


def _truncate_time(raw: str) -> str:
    """去除时间字符串中的小数秒，保留到秒精度。

    "2026-07-20 02:56:12.723000" → "2026-07-20 02:56:12"
    """
    match = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", raw)
    return match.group(1) if match else raw


def _format_range(data_range: dict) -> str:
    start = data_range.get("开始时间") or data_range.get("start")
    end = data_range.get("结束时间") or data_range.get("end")
    if start and end:
        return f"{_truncate_time(str(start))} ～ {_truncate_time(str(end))}"
    return "未提供"


def _score_text(score: float | None) -> str:
    return "未评价" if score is None else f"{score:.1f} / 100"


def _confidence_standard_section(report: ReportModel) -> str:
    """Render the static confidence policy without recalculating a score."""

    return "\n".join(
        (
            "## 评分置信度说明",
            "",
            f"本报告覆盖率口径：{coverage_definition(report.request.scope)}",
            "",
            "| 条件 | 评分置信度 |",
            "| --- | --- |",
            "| 无可评分证据或评分未生成 | 未评价 |",
            "| 覆盖率小于 50% | 低 |",
            "| 覆盖率 50%（含）至 80%（不含） | 中 |",
            "| 覆盖率 80%（含）及以上 | 高 |",
        )
    )


def _is_non_finite_number(value: object) -> bool:
    try:
        return not math.isfinite(value)
    except (TypeError, ValueError):
        return False


def _score_badge(score: float | None) -> str:
    if score is None or _is_non_finite_number(score):
        return "⚪ **未评价**"
    stars = (
        "⭐⭐⭐⭐⭐"
        if score >= 90
        else "⭐⭐⭐⭐☆"
        if score >= 80
        else "⭐⭐⭐☆☆"
        if score >= 70
        else "⭐⭐☆☆☆"
        if score >= 60
        else "⭐☆☆☆☆"
    )
    return f"**{score:.1f} / 100**<br>{stars}"


def _status_badge(value: str, *, confidence: bool = False) -> str:
    normalized = value.strip().lower()
    if confidence:
        icon = (
            "🟢"
            if normalized in {"高", "high"}
            else "🟡"
            if normalized in {"中", "medium"}
            else "🟠"
            if normalized in {"低", "low"}
            else "⚪"
        )
    elif "待核验" in value:
        icon = "🟠"
    elif normalized in {"健康", "低", "充分", "health", "low", "sufficient"}:
        icon = "🟢"
    elif normalized in {"需关注", "中", "medium"}:
        icon = "🟡"
    elif normalized in {"异常", "高", "abnormal", "high"}:
        icon = "🔴"
    else:
        icon = "⚪"
    return f"{icon} **{value}**"


def _health_status(score: float | None) -> str:
    """分值区间映射 → 健康状态（v2.2 统一：健康≥80 / 需关注60～79 / 异常≤59）"""
    if score is None or _is_non_finite_number(score):
        return "未评价"
    if score >= 80:
        return "健康"
    if score >= 60:
        return "需关注"
    return "异常"


def _risk_level_from_score(score: float | None) -> str:
    """分值区间映射 → 风险等级（v2.2 统一：低≥70 / 中50～69 / 高≤49）"""
    if score is None or _is_non_finite_number(score):
        return "数据不足"
    if score >= 70:
        return "低"
    if score >= 50:
        return "中"
    return "高"


def _severity_from_score(score: float | None) -> str:
    if score is None or _is_non_finite_number(score):
        return "待核验"
    if score <= 49:
        return "高"
    if score <= 69:
        return "中"
    return "低"


def _display_cell(value: object) -> str:
    if value is None:
        return "—"
    if isinstance(value, str) and value.strip().lower() in {
        "nan",
        "inf",
        "+inf",
        "-inf",
        "infinity",
        "+infinity",
        "-infinity",
    }:
        return "—"
    if _is_non_finite_number(value):
        return "—"
    return str(value)


def _format_percentage(value: object) -> str:
    if _display_cell(value) == "—":
        return "—"
    return f"{value:.1f}%"


def _trend_badge(label: str) -> str:
    return {
        "上升": "📈",
        "下降": "📉",
        "稳定": "➖",
        "波动": "〰",
    }.get(label, "⚪")


def _assessment_rows(report: ReportModel) -> Iterable[str]:
    for assessment in report.assessments:
        metric = assessment.metric
        if not metric.code:
            continue
        ratio = "-" if assessment.normal_ratio is None else f"{assessment.normal_ratio:.1f}%"
        yield (
            f"| {metric.name} | {metric.code} | {metric.category} | "
            f"{assessment.sample_count} | {assessment.normal_count} | "
            f"{assessment.abnormal_count} | {ratio} | {assessment.status} |"
        )


def _metric_sample_count(metric: Optional[TelemetryMetric]) -> int:
    if metric is None:
        return 0
    if metric.value_counts:
        return sum(metric.value_counts.values())
    return len(metric.samples)


def _compute_value_range(metric: Optional[TelemetryMetric]) -> Optional[str]:
    """从遥测样本或 ClickHouse 聚合摘要中提取实际值的最小值和最大值。"""
    if metric is None:
        return None
    # 优先从原始样本计算
    if metric.samples:
        values = []
        for sample in metric.samples:
            val = sample.get("value")
            if val is not None:
                try:
                    values.append(float(val))
                except (TypeError, ValueError):
                    continue
        if values:
            min_val = min(values)
            max_val = max(values)
            if min_val == max_val:
                return f"{min_val:.1f}"
            return f"{min_val:.1f} ～ {max_val:.1f}"
    # 回退：ClickHouse 聚合提供的直接 min/max
    if metric.min_value is not None and metric.max_value is not None:
        if not math.isfinite(metric.min_value) or not math.isfinite(metric.max_value):
            return None
        if metric.min_value == metric.max_value:
            return f"{metric.min_value:.1f}"
        return f"{metric.min_value:.1f} ～ {metric.max_value:.1f}"
    return None


def _thermal_heater_evidence(report: ReportModel) -> dict[str, dict[str, object]]:
    evidence = report.evidence.get("thermal_key_telemetry") if isinstance(report.evidence, dict) else None
    items = evidence.get("items") if isinstance(evidence, dict) else None
    if not isinstance(items, list):
        return {}
    return {
        str(item["code"]): item
        for item in items
        if isinstance(item, dict) and isinstance(item.get("code"), str)
    }


def _thermal_autonomy_badge(value: object) -> str:
    if value == "准":
        return "🟢 **准**"
    if value == "禁":
        return "⚪ **禁**"
    return "—"


def _thermal_duty_cycle(value: object) -> str:
    if isinstance(value, bool):
        return "—"
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(numeric) or numeric < 0 or numeric > 100:
        return "—"
    return f"**{numeric:.1f}%**"


def _thermal_assessment_rows(report: ReportModel) -> Iterable[str]:
    assessments = {
        assessment.metric.code: assessment
        for assessment in report.assessments
        if assessment.metric.code
    }
    metrics = {metric.code: metric for metric in report.metrics if metric.code}
    heater_evidence = _thermal_heater_evidence(report)
    for parameter in thermal_template_parameters():
        assessment: Optional[MetricAssessment] = assessments.get(parameter.code)
        metric = metrics.get(parameter.code)
        value_range = _compute_value_range(metric)

        if assessment is not None and assessment.assessment_state == "missing":
            sample_count = normal_count = normal_ratio = None
        elif assessment is not None:
            sample_count = assessment.sample_count
            normal_count = assessment.normal_count
            normal_ratio = assessment.normal_ratio
        else:
            sample_count = normal_count = normal_ratio = None

        # 正常比例显示为 "XX.X%（正常数/有效样本数）"
        if normal_ratio is not None and math.isfinite(normal_ratio):
            ratio_str = f"{normal_ratio:.1f}%（{_display_cell(normal_count)}/{_display_cell(sample_count)}）"
        else:
            ratio_str = _display_cell(None)

        value_range_str = _display_cell(value_range)
        heater = heater_evidence.get(parameter.code, {})

        yield (
            f"| **{parameter.name}** | **{parameter.code}** | {parameter.category} | "
            f"**{parameter.minimum:g} ～ {parameter.maximum:g}** | **{value_range_str}** | "
            f"**{ratio_str}** | {_thermal_autonomy_badge(heater.get('autonomy_state'))} | "
            f"{_thermal_duty_cycle(heater.get('heater_duty_cycle'))} |"
        )


def _append_thermal_trends(lines: list[str], report: ReportModel) -> None:
    lines.extend(["", "## 📈 三、状态变化趋势", ""])
    titles = (
        ("核心温度", "### 3.1 核心温度趋势"),
        ("部件温度", "### 3.2 关键部件温度趋势"),
    )
    for group, heading in titles:
        lines.extend([heading, ""])
        charts = [chart for chart in report.charts if chart.get("group") == group]
        trend_label = str(charts[0].get("trend_label") or "未评价") if charts else "未评价"
        if charts:
            for chart in charts:
                lines.extend([f"![{chart['caption']}]({chart['relative_path']})", ""])
        else:
            lines.extend(["未返回该参数组的连续时序，无法进行趋势判读。", ""])
        lines.extend(
            [
                "> 📌 **趋势结论**",
                (
                    f"> {_trend_badge(trend_label)} **{trend_label}**。"
                    "已按同一评估时间窗呈现温度时序与阈值参考；连续时序缺失时不得补绘或推断趋势。"
                ),
                "",
            ]
        )


def _format_measurement_value_counts(value_counts: dict[str, int]) -> str:
    if not value_counts:
        return "-"
    return "、".join(
        f"{value}（{count:,}）" for value, count in sorted(value_counts.items())
    )


def _measurement_assessment_rows(report: ReportModel) -> Iterable[str]:
    assessments = {
        assessment.metric.code: assessment
        for assessment in report.assessments
        if assessment.metric.code
    }
    metrics = {metric.code: metric for metric in report.metrics if metric.code}
    for parameter in measurement_template_parameters():
        assessment = assessments.get(parameter.code)
        metric = metrics.get(parameter.code) or (
            assessment.metric if assessment is not None else None
        )
        raw_sample_count = sum(metric.value_counts.values()) if metric else 0
        distribution = _format_measurement_value_counts(
            metric.value_counts if metric else {}
        )
        yield (
            f"| {parameter.name} | {parameter.code} | {parameter.category} | "
            f"{raw_sample_count:,} | {distribution} |"
        )


def _render_measurement_status_report(report: ReportModel) -> str:
    """Render the measurement template with ClickHouse-only key telemetry results."""

    risk_level = str(report.risk.get("risk_level") or _risk_level_from_score(report.score))

    lines = [
        f"# {report.title}",
        "",
        f"> 评估周期：{report.request.period}",
        f"> 数据范围：{_format_range(report.data_range)}",
        f"> 原始数据：{report.source_path}",
        "",
        "## 📊 一、总体健康状态",
        "",
        "| 健康评分 | 健康状态 | 风险等级 | 区间一致性 |",
        "|:---:|---|---|:---:|",
        (
            f"| {_score_badge(report.score)} | "
            f"{_status_badge(_health_status(report.score))} | "
            f"{_status_badge(risk_level)} | "
            f"**{_format_percentage(report.coverage_ratio)}** |"
        ),
        "",
        "## 📋 二、关键遥测项总结",
        "",
        "| 参数名称 | 遥测代号 | 类别 | 原始样本数 | 观测状态值／分布 |",
        "|---|---|---|---:|---|",
    ]
    lines.extend(_measurement_assessment_rows(report))
    lines.extend(["", "## 📈 三、状态变化趋势", ""])
    state_charts = [
        chart
        for chart in report.charts
        if isinstance(chart.get("kind"), str)
        and chart["kind"].startswith("measurement_")
        and chart["kind"].endswith("_timeline")
    ]
    if state_charts:
        for index, chart in enumerate(state_charts, start=1):
            lines.extend(
                [
                    f"### 3.{index} {chart['caption']}",
                    "",
                    f"![{chart['caption']}]({chart['relative_path']})",
                    "",
                    "> 📌 **趋势结论**",
                    "",
                    f"{{根据 {chart.get('kind', '趋势图')} 的状态文本时序变化趋势填写，无连续有效状态时序时注明。}}",
                    "",
                ]
            )
    else:
        lines.extend(["未返回连续有效状态时序，无法进行图表判读。", ""])
    lines.extend(["## ⚠️ 四、异常提醒与分析", ""])
    anomalies = [event for event in report.anomalies if event.get("code")]
    if anomalies:
        lines.extend(
            [
                "| 参数名称 | 遥测代号 | 异常类型 | 发生次数 | 原始时间 |",
                "|---|---|---|---:|---|",
            ]
        )
        for event in anomalies:
            timestamps = "、".join(event.get("timestamps", [])[:3]) or "未提供"
            lines.append(
                f"| {event.get('name')} | {event.get('code')} | {event.get('type', '异常')} | "
                f"{event.get('count', 0)} | {timestamps} |"
            )
    else:
        lines.append("🟢 本周期未发现具备遥测代号和时间证据的异常事件。")
    lines.extend(
        [
            "",
            "**异常综合分析**：{按同窗证据说明异常是否得到主备应答机、相关锁定／同步标志或关联业务状态交叉核验；证据不足时明确标注「待核验」。}",
            "",
        ]
    )
    lines.extend(["", "## 🛡️ 五、风险评估", "", "| 风险维度 | 评估结果 |", "|---|---|"])
    severity = str(report.risk.get("severity") or _severity_from_score(report.score))
    risk_dims = [
        ("异常严重度", _status_badge(severity)),
        ("持续性", report.risk.get("duration", "未评价")),
        ("影响范围", "仅限测传分系统；未做跨系统归因"),
        ("数据完整性", report.risk.get("data_completeness", "未评价")),
    ]
    for label, value in risk_dims:
        lines.append(f"| {label} | {value} |")
    lines.append(f"| **综合风险** | {_status_badge(risk_level)} |")
    lines.extend(["", "## ✅ 六、建议与结论", ""])
    if report.score is None:
        lines.append("- 💡 请补充可按太乙判据注册表解码的测传关键遥测，再进行健康评分。")
    elif report.score < 70:
        lines.append("- 💡 建议优先复核异常链路的 ClickHouse 原始遥测和关联应答机状态。")
    else:
        lines.append("- 💡 建议按既定周期持续观测已评价关键链路的状态变化。")
    lines.append("- 🔍 建议复核本周期评分、异常事件来源及可用遥测记录。")
    lines.append("- 📅 建议在后续同一评估时间窗持续观测测传遥测状态。")
    for conclusion in report.conclusions:
        lines.append(f"- {conclusion}。")
    lines.extend(
        [
            "",
            "> **📌 本周期结论**",
            ">",
            (
                f"> 测传系统健康评分 {_score_badge(report.score)}，"
                f"综合风险 {_status_badge(risk_level)}。"
            ),
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _render_thermal_status_report(report: ReportModel) -> str:
    """按热控专属模板渲染，完整保留目录中的 16 项关键遥测。

    .. deprecated::
        实际路由已切到 ``_render_thermal_presentation``，此函数保留仅供回退。
    """

    risk_level = str(report.risk.get("risk_level") or _risk_level_from_score(report.score))
    severity = str(report.risk.get("severity") or _severity_from_score(report.score))

    lines = [
        f"# {report.title}",
        "",
        f"> 评估周期：{report.request.period}",
        f"> 数据范围：{_format_range(report.data_range)}",
        f"> 原始数据：{report.source_path}",
        "",
        "## 📊 一、总体健康状态",
        "",
        "| 健康评分 | 健康状态 | 风险等级 | 区间一致性 |",
        "|:---:|---|---|:---:|",
        (
            f"| {_score_badge(report.score)} | "
            f"{_status_badge(_health_status(report.score))} | "
            f"{_status_badge(risk_level)} | "
            f"**{_format_percentage(report.coverage_ratio)}** |"
        ),
        "",
        "## 📋 二、关键遥测项总结",
        "",
        "| 参数名称 | 遥测代号 | 类别 | 阈值范围（℃） | 遥测值范围 | 正常比例 | 自主准禁标志 | 加热占空比 |",
        "|---|---|---|---|---|---:|---|---:|",
    ]
    lines.extend(_thermal_assessment_rows(report))
    _append_thermal_trends(lines, report)

    lines.extend(["## ⚠️ 四、异常提醒与分析", ""])
    displayable_anomalies = [event for event in report.anomalies if event.get("code")]
    if displayable_anomalies:
        lines.extend(
            [
                "| 参数名称 | 遥测代号 | 异常类型 | 发生次数 | 原始时间 | 原始数据字段路径 |",
                "|---|---|---|---:|---|---|",
            ]
        )
        for event in displayable_anomalies:
            timestamps = ", ".join(event.get("timestamps", [])[:3]) or "未提供"
            lines.append(
                f"| {event.get('name')} | {event.get('code')} | {event.get('type', '异常')} | "
                f"{event.get('count', 0)} | {timestamps} | {event.get('source_path', '原始结果')} |"
            )
    else:
        lines.append("🟢 **本周期未发现具备遥测代号和来源记录的异常事件。**")

    lines.extend(["", "## 🛡️ 五、风险评估", "", "| 风险维度 | 评估结果 |", "|---|---|"])
    risk_dims = [
        ("异常严重度", _status_badge(severity)),
        ("持续性", report.risk.get("duration", "未评价")),
        ("影响范围", "仅限指定分系统；未做跨系统归因"),
        ("数据完整性", report.risk.get("data_completeness", "未评价")),
    ]
    for label, value in risk_dims:
        lines.append(f"| {label} | {value} |")
    lines.append(f"| **综合风险** | {_status_badge(risk_level)} |")

    lines.extend(["", "## ✅ 六、建议与结论", ""])
    if risk_level in {"数据不足", "待核验风险"}:
        lines.append("- 💡 请补充热控关键遥测的有效样本、连续时序及对应判据后重新评估。")
    elif risk_level == "高":
        lines.append("- 💡 建议地面优先复核超限测点的原始遥测，并检查关联部件热控状态。")
    else:
        lines.append("- 💡 建议按既定周期持续观测核心温度及关键部件温度趋势。")
    lines.append("- 🔍 建议复核本周期评分、异常事件来源及可用遥测记录。")
    lines.append("- 📅 建议在后续同一评估时间窗持续观测热控遥测状态。")
    for conclusion in report.conclusions:
        lines.append(f"- {conclusion}。")
    lines.extend(
        [
            "",
            "> **📌 本周期结论**",
            ">",
            f"> {_thermal_conclusion_card(report, risk_level)}",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _specialized_recommendations(report: ReportModel, *, scope: str, risk_level: str) -> list[str]:
    if report.score is None:
        first = f"💡 请补充可评价的{scope}关键遥测后重新评估。"
    elif risk_level in {"高", "待核验风险", "数据不足"}:
        first = f"💡 建议优先复核{scope}异常证据及关联遥测。"
    else:
        first = f"💡 建议按既定周期持续观测{scope}关键遥测变化。"
    return [
        first,
        "🔍 建议复核本周期评分、异常事件来源及可用遥测记录。",
        f"📅 建议在后续同一评估时间窗持续观测{scope}遥测状态。",
        *(str(value).rstrip("。") for value in report.conclusions),
    ]


def _thermal_conclusion_card(report: ReportModel, risk_level: str) -> str:
    """Build one actionable thermal summary from controlled report evidence."""

    total = len(thermal_template_parameters())
    evaluated = sum(
        assessment.assessment_state == "evaluated" for assessment in report.assessments
    )
    abnormal = sum(
        assessment.assessment_state == "evaluated" and assessment.abnormal_count > 0
        for assessment in report.assessments
    )
    heater_evidence = _thermal_heater_evidence(report)
    heater_complete = sum(
        item.get("autonomy_state") in {"准", "禁"}
        and _thermal_duty_cycle(item.get("heater_duty_cycle")) != "—"
        for item in heater_evidence.values()
    )
    health = _health_status(report.score)
    if report.score is None or health == "未评价":
        return (
            f"热控系统暂未形成健康评价：仅获得 {evaluated}/{total} 项可判读关键温度；"
            "请补充连续温度与主加热器状态遥测后重新评估。"
        )
    if abnormal:
        return (
            f"热控系统当前为{health}，但有 {abnormal} 项关键温度出现超限，综合风险为{risk_level}；"
            "请优先复核超限温度及其关联主加热器状态。"
        )
    if evaluated < total:
        return (
            f"热控系统当前为{health}，已评价 {evaluated}/{total} 项关键温度且未见已评价项超限；"
            "请补充缺失遥测后持续观测。"
        )
    if heater_complete < total:
        return (
            f"热控系统当前为{health}，{total} 项关键温度未见超限，但仅 {heater_complete}/{total} 项具备主加热器状态统计；"
            "请补充缺失状态遥测并持续观测。"
        )
    return (
        f"热控系统当前为{health}，{total} 项关键温度未见超限且主加热器状态统计完整，综合风险为{risk_level}；"
        "建议按既定周期持续观测。"
    )


def _specialized_risk_rows(report: ReportModel, *, risk_level: str, scope: str) -> str:
    severity = str(report.risk.get("severity") or _severity_from_score(report.score))
    rows = [
        f"| 异常严重度 | {_status_badge(severity)} |",
        f"| 持续性 | {report.risk.get('duration', '未评价')} |",
        f"| 影响范围 | 仅限{scope}；未做跨系统归因 |",
        f"| 数据完整性 | {report.risk.get('data_completeness', '未评价')} |",
        f"| **综合风险** | {_status_badge(risk_level)} |",
    ]
    return "\n".join(rows)


def _render_measurement_presentation(report: ReportModel) -> str:
    risk_level = str(report.risk.get("risk_level") or _risk_level_from_score(report.score))
    counter_charts = [
        chart
        for chart in report.charts
        if chart.get("kind") == "measurement_counter_trend"
    ]
    trend_lines: list[str] = []
    for index, chart in enumerate(counter_charts, start=1):
        trend_lines.extend(
            [
                f"### 3.{index} {chart['caption']}",
                "",
                f"![{chart['caption']}]({chart['relative_path']})",
                "",
            ]
        )
    if not trend_lines:
        trend_lines.append("未返回连续有效计数时序，无法进行图表判读。")
    anomalies = [event for event in report.anomalies if event.get("code")]
    anomaly_rows = [
        (
            f"| {event.get('name')} | {event.get('code')} | {event.get('type', '异常')} | "
            f"{event.get('count', 0)} | {'、'.join(event.get('timestamps', [])[:3]) or '未提供'} |"
        )
        for event in anomalies
    ] or ["| 🟢 本周期未发现异常 | - | - | 0 | - |"]
    slots = {
        "report_title": report.title,
        "report_metadata": f"**评估周期**：{report.request.period}\n\n**实际数据覆盖**：{_format_range(report.data_range)}",
        "overview_row": (
            f"| {_score_badge(report.score)} | {_status_badge(_health_status(report.score))} | "
            f"{_status_badge(risk_level)} | **{_format_percentage(report.coverage_ratio)}** |"
        ),
        "overall_assessment": "**总体评估**：健康评分、状态和风险均由已校验关键遥测确定性生成。",
        "key_telemetry_rows": "\n".join(_measurement_assessment_rows(report)),
        "trend_sections": "\n".join(trend_lines),
        "anomaly_rows": "\n".join(anomaly_rows),
        "anomaly_analysis": "**异常综合分析**：异常事件按同一评估时间窗的可追溯证据汇总。",
        "risk_rows": _specialized_risk_rows(report, risk_level=risk_level, scope="测传分系统"),
        "recommendation_rows": "\n".join(
            f"{index}. {value}" for index, value in enumerate(_specialized_recommendations(report, scope="测传", risk_level=risk_level), start=1)
        ),
        "conclusion_card": f"测传系统健康评分 {_score_badge(report.score)}，综合风险 {_status_badge(risk_level)}。",
        "confidence_standard": _confidence_standard_section(report),
    }
    return render_presentation(load_presentation("measurement_status"), slots)


def _render_thermal_presentation(report: ReportModel) -> str:
    risk_level = str(report.risk.get("risk_level") or _risk_level_from_score(report.score))
    trend_lines: list[str] = []
    for index, (group, title) in enumerate(
        (
            ("核心温度", "核心温度趋势"),
            ("部件温度（1/2）", "关键部件温度趋势（1/2）"),
            ("部件温度（2/2）", "关键部件温度趋势（2/2）"),
        ),
        start=1,
    ):
        charts = [chart for chart in report.charts if chart.get("group") == group]
        trend_lines.extend([f"### 3.{index} {title}", ""])
        if charts:
            trend_lines.extend(f"![{chart['caption']}]({chart['relative_path']})\n" for chart in charts)
        else:
            trend_lines.append("未返回该参数组的连续时序，无法进行趋势判读。")
    anomalies = [event for event in report.anomalies if event.get("code")]
    anomaly_rows = [
        (
            f"| {event.get('name')} | {event.get('code')} | {event.get('type', '异常')} | "
            f"{event.get('count', 0)} | {', '.join(event.get('timestamps', [])[:3]) or '未提供'} |"
        )
        for event in anomalies
    ] or ["> 🟢 本周期未发现异常事件。"]
    slots = {
        "report_title": report.title,
        "report_metadata": f"**评估周期**：{report.request.period}\n\n**实际数据覆盖**：{_format_range(report.data_range)}",
        "overview_row": (
            f"| {_score_badge(report.score)} | {_status_badge(_health_status(report.score))} | "
            f"{_status_badge(risk_level)} | **{_format_percentage(report.coverage_ratio)}** |"
        ),
        "overall_assessment": (
            "**健康评分说明**：由已校验的关键温度遥测是否处于阈值范围内确定。\n\n"
            "**区间一致性说明**：请求评估时间窗内，具备有效连续遥测的实际时间跨度占比。"
        ),
        "key_telemetry_rows": "\n".join(_thermal_assessment_rows(report)),
        "trend_sections": "\n".join(trend_lines),
        "anomaly_rows": "\n".join(anomaly_rows),
        "anomaly_analysis": "**异常综合分析**：异常事件按同一评估时间窗的可追溯证据汇总。",
        "risk_rows": _specialized_risk_rows(report, risk_level=risk_level, scope="热控分系统"),
        "recommendation_rows": "\n".join(
            f"{index}. {value}" for index, value in enumerate(_specialized_recommendations(report, scope="热控", risk_level=risk_level), start=1)
        ),
        "conclusion_card": _thermal_conclusion_card(report, risk_level),
    }
    return render_presentation(load_presentation("thermal_status"), slots)


_ROUTE_KEY_TELEMETRY_SCHEMA = "route_key_telemetry_v1"
_ROUTE_ITEM_STATES = frozenset(("missing", "unreadable", "uncertain", "evaluated"))
_ROUTE_ITEM_STATUSES = frozenset(("正常", "需关注", "未评价"))


def _escape_route_evidence(value: object) -> str:
    """Render untrusted route evidence as one safe Markdown cell or inline value."""

    displayed = _display_cell(value)
    if displayed == "—":
        return displayed
    return (
        displayed.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\\", r"\\")
        .replace("|", r"\|")
        .replace("[", r"\[")
        .replace("]", r"\]")
        .replace("(", r"\(")
        .replace(")", r"\)")
        .replace("\r", " ")
        .replace("\n", " ")
        .strip()
        or "—"
    )


def _is_nonnegative_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_finite_or_none(value: object) -> bool:
    return value is None or (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _validated_route_key_telemetry(report: ReportModel) -> dict | None:
    """Accept only a complete route_key_telemetry_v1 payload for display."""

    if not isinstance(report.evidence, dict):
        return None
    evidence = report.evidence.get("route_key_telemetry")
    if not isinstance(evidence, dict) or evidence.get("schema_version") != _ROUTE_KEY_TELEMETRY_SCHEMA:
        return None
    summary, items = evidence.get("summary"), evidence.get("items")
    parameters = router_template_parameters()
    parameter_by_code = {parameter.code: parameter for parameter in parameters}
    if not isinstance(summary, dict) or not isinstance(items, list) or len(items) != len(parameters):
        return None
    if summary.get("expected_count") != len(parameters) or not all(
        _is_nonnegative_integer(summary.get(key))
        for key in ("found_count", "raw_returned_count", "readable_count", "evaluable_count")
    ):
        return None
    missing_codes = summary.get("missing_codes")
    empty_value_codes = summary.get("empty_value_codes")
    unreadable_codes = summary.get("unreadable_codes")
    if not all(isinstance(codes, list) for codes in (missing_codes, empty_value_codes, unreadable_codes)):
        return None
    if any(
        code not in parameter_by_code
        for codes in (missing_codes, empty_value_codes, unreadable_codes)
        for code in codes
    ):
        return None
    seen_codes: set[str] = set()
    observed_missing_codes: list[str] = []
    observed_empty_value_codes: list[str] = []
    observed_unreadable_codes: list[str] = []
    readable_count = evaluable_count = 0
    for item in items:
        if not isinstance(item, dict):
            return None
        code = item.get("code")
        parameter = parameter_by_code.get(code)
        required = {
            "code", "name", "category", "raw_sample_count", "normal_count",
            "abnormal_count", "unclassified_count", "assessment_state", "status",
            "empty_value_count", "valid_sample_count", "first_time", "last_time", "message", "trace",
        }
        if parameter is None or code in seen_codes or not required.issubset(item):
            return None
        if item.get("name") != parameter.name or item.get("category") != parameter.category:
            return None
        if not all(_is_nonnegative_integer(item.get(key)) for key in (
            "raw_sample_count", "normal_count", "abnormal_count", "unclassified_count",
            "empty_value_count", "valid_sample_count",
        )):
            return None
        if item["normal_count"] + item["abnormal_count"] != item["valid_sample_count"]:
            return None
        if (
            item["normal_count"] + item["abnormal_count"] + item["unclassified_count"]
            + item["empty_value_count"] > item["raw_sample_count"]
        ):
            return None
        if item.get("assessment_state") not in _ROUTE_ITEM_STATES or item.get("status") not in _ROUTE_ITEM_STATUSES:
            return None
        if not isinstance(item.get("message"), str) or not isinstance(item.get("trace"), dict):
            return None
        if any(item.get(key) is not None and not isinstance(item.get(key), str) for key in ("first_time", "last_time")):
            return None
        if parameter.category == "系统资源":
            if not {"min_value", "max_value", "series"}.issubset(item):
                return None
            if not _is_finite_or_none(item["min_value"]) or not _is_finite_or_none(item["max_value"]):
                return None
            if (
                item["min_value"] is not None
                and item["max_value"] is not None
                and item["min_value"] > item["max_value"]
            ):
                return None
            if not isinstance(item["series"], list):
                return None
        else:
            if not {"value_counts", "state_samples"}.issubset(item):
                return None
            if not isinstance(item["value_counts"], list) or not isinstance(item["state_samples"], list):
                return None
            for entry in item["value_counts"]:
                if not isinstance(entry, dict) or not {"value", "sample_count"}.issubset(entry):
                    return None
                if not _is_nonnegative_integer(entry["sample_count"]):
                    return None
        seen_codes.add(code)
        if item["raw_sample_count"] == 0:
            observed_missing_codes.append(code)
        elif item["assessment_state"] == "missing":
            observed_empty_value_codes.append(code)
        elif item["assessment_state"] == "unreadable":
            observed_unreadable_codes.append(code)
        if item["valid_sample_count"] > 0:
            readable_count += 1
        if item["assessment_state"] == "evaluated" and item["valid_sample_count"] >= 3:
            evaluable_count += 1
    raw_returned_count = len(parameters) - len(observed_missing_codes)
    if seen_codes != set(parameter_by_code) or any(
        summary[key] != value
        for key, value in (
            ("found_count", raw_returned_count),
            ("raw_returned_count", raw_returned_count),
            ("readable_count", readable_count),
            ("evaluable_count", evaluable_count),
        )
    ):
        return None
    if any(
        set(actual) != set(expected) or len(actual) != len(set(actual))
        for actual, expected in (
            (missing_codes, observed_missing_codes),
            (empty_value_codes, observed_empty_value_codes),
            (unreadable_codes, observed_unreadable_codes),
        )
    ):
        return None
    return evidence


def _router_key_telemetry_rows(report: ReportModel, evidence: dict | None) -> Iterable[str]:
    """Render only the ClickHouse aggregate retained in route evidence.

    Columns follow the whole-satellite per-subsystem five-column contract:
    参数名称 | 遥测代号 | 遥测定义 | 取值分布 | 正常比例
    """

    _TELEMETRY_DEFINITIONS: dict[str, str] = {
        "TML006": "CPU 占用率（%）",
        "TML007": "内存占用率（%）",
        "TML008": "磁盘占用率（%）",
        "TML013": "0=正常,1~4=Docker异常,5=容器个数异常,6=启动时间异常",
        "TML017": "0=正常执行",
        "TML021": "0=开启,1=关闭,2=未知",
        "TML022": "0=开启,1=关闭,2=未知",
        "TML029": "0=开启,1=关闭,2=未知",
        "TML036": "0=开启,1=关闭,2=未知",
        "TML043": "0=开启,1=关闭,2=未知",
        "TML050": "0=开启,1=关闭,2=未知",
        "TML057": "0=开启,1=关闭,2=未知",
        "TML064": "0=开启,1=关闭,2=未知",
        "TML071": "0=开启,1=关闭,2=未知",
        "TML078": "0=开启,1=关闭,2=未知",
        "TML085": "0=开启,1=关闭,2=未知",
        "TML092": "0=开启,1=关闭,2=未知",
        "TML099": "0=开启,1=关闭,2=未知",
        "TML106": "0=开启,1=关闭,2=未知",
        "TML113": "0=开启,1=关闭,2=未知",
        "TML120": "0=开启,1=关闭,2=未知",
        "TML127": "0=开启,1=关闭,2=未知",
    }

    def _derive_normal_ratio(item: dict) -> str:
        """Derive the 正常比例 cell from route ClickHouse aggregate evidence."""
        state = str(item.get("assessment_state", ""))
        if state != "evaluated":
            return "—"
        normal_count = item.get("normal_count")
        valid_count = item.get("valid_sample_count")
        if normal_count is None or valid_count is None or valid_count == 0:
            return "—"
        ratio = round(normal_count / valid_count * 100, 1)
        return f"{ratio}%（{normal_count}/{valid_count}）"

    items = evidence.get("items", []) if evidence is not None else []
    items_by_code = {
        str(item.get("code")): item
        for item in items
        if isinstance(item, dict) and item.get("code")
    }
    for parameter in router_template_parameters():
        item = items_by_code.get(parameter.code, {})
        definition = _TELEMETRY_DEFINITIONS.get(parameter.code, parameter.category)
        if not item:
            yield f"| {parameter.name} | {parameter.code} | {definition} | — | — |"
            continue
        if parameter.category == "系统资源":
            minimum, maximum = item.get("min_value"), item.get("max_value")
            if minimum is None or maximum is None:
                observation = "—"
            elif minimum == maximum:
                observation = _escape_route_evidence(minimum)
            else:
                observation = f"{_escape_route_evidence(minimum)} ～ {_escape_route_evidence(maximum)}"
        else:
            raw_counts = item.get("value_counts", [])
            if isinstance(raw_counts, dict):
                counts = raw_counts.items()
            elif isinstance(raw_counts, list):
                counts = (
                    (entry.get("value"), entry.get("sample_count"))
                    for entry in raw_counts
                    if isinstance(entry, dict)
                )
            else:
                counts = ()
            formatted = [
                f"{_escape_route_evidence(value)}（{_escape_route_evidence(count)}）"
                for value, count in counts
            ]
            observation = "、".join(formatted) or "—"
        yield (
            f"| {parameter.name} | {parameter.code} | {definition} | "
            f"{observation} | {_derive_normal_ratio(item)} |"
        )


def _router_trend_sections(report: ReportModel, *, evidence_available: bool) -> str:
    """Render the three resource charts and the status matrix without inventing data."""

    charts = {
        str(chart.get("kind")): chart
        for chart in report.charts
        if isinstance(chart, dict) and chart.get("kind")
    }
    groups = (
        (
            "系统资源趋势",
            ("route_cpu_trend", "route_memory_trend", "route_disk_trend"),
        ),
        ("路由运行与端口状态矩阵", ("route_state_matrix",)),
    )
    lines: list[str] = []
    for index, (title, kinds) in enumerate(groups, start=1):
        lines.extend((f"### 3.{index} {title}", ""))
        matching = [charts[kind] for kind in kinds if kind in charts] if evidence_available else []
        if matching:
            for chart in matching:
                caption = _escape_route_evidence(chart.get("caption"))
                relative_path = _escape_route_evidence(chart.get("relative_path"))
                lines.extend((f"![{caption}]({relative_path})", ""))
        else:
            lines.extend(("未返回该图表所需的同窗 ClickHouse 时序证据。", ""))
    return "\n".join(lines).rstrip()


def _router_anomaly_source(event: dict) -> str:
    source = str(event.get("source") or event.get("source_kind") or "").strip()
    if source.lower() == "clickhouse" or "clickhouse" in str(event.get("source_path", "")).lower():
        return "ClickHouse"
    return "Q01"


def _render_router_presentation(report: ReportModel) -> str:
    """Render the route report with ClickHouse health and Q01 anomaly evidence."""

    route_evidence = _validated_route_key_telemetry(report)
    summary = route_evidence["summary"] if route_evidence is not None else {}
    expected = _escape_route_evidence(summary.get("expected_count"))
    raw_returned = _escape_route_evidence(summary.get("raw_returned_count"))
    readable = _escape_route_evidence(summary.get("readable_count"))
    evaluable = _escape_route_evidence(summary.get("evaluable_count"))
    risk_level = str(report.risk.get("risk_level") or _risk_level_from_score(report.score))
    anomaly_rows = []
    for event in (event for event in report.anomalies if isinstance(event, dict) and event.get("code")):
        if route_evidence is None and _router_anomaly_source(event) == "ClickHouse":
            continue
        timestamps = event.get("timestamps", [])
        if isinstance(timestamps, list):
            timestamp_text = "、".join(_escape_route_evidence(value) for value in timestamps[:3]) or "—"
        else:
            timestamp_text = _escape_route_evidence(event.get("time") or event.get("first_time"))
        source = _router_anomaly_source(event)
        anomaly_rows.append(
            f"| {_escape_route_evidence(event.get('name'))} | {_escape_route_evidence(event.get('code'))} | "
            f"{source}｜{_escape_route_evidence(event.get('type') or '异常')} | "
            f"{_escape_route_evidence(event.get('count'))} | {timestamp_text} |"
        )
    if not anomaly_rows:
        anomaly_rows.append("| — | — | 本周期未发现可追溯异常 | 0 | — |")
    missing_codes = [
        *summary.get("missing_codes", []),
        *summary.get("empty_value_codes", []),
        *summary.get("unreadable_codes", []),
    ]
    missing_text = "、".join(_escape_route_evidence(code) for code in missing_codes) if missing_codes else "无"
    completeness = (
        f"原始返回 {raw_returned}/{expected} 项；可判读 {readable}/{expected} 项；"
        f"满足评分门槛 {evaluable}/{expected} 项"
    )
    clickhouse_overview = (
        f"ClickHouse 同窗核心遥测总体判读：健康评分 {_score_badge(report.score)}，"
        f"{completeness}；风险等级 {_status_badge(risk_level)}。"
        if route_evidence is not None
        else "ClickHouse 同窗核心遥测输入不可用：未通过 route_key_telemetry_v1 完整性校验，健康评分未评价。"
    )
    anomaly_analysis = (
        "**异常证据来源说明**：`Q01` 提供原始异常事件，`ClickHouse` 提供健康结论和同窗异常证据；"
        "两类证据分列展示，Q01 不参与健康评分计算。"
        if route_evidence is not None
        else "**异常证据来源说明**：ClickHouse 时序输入不可用，仅保留 Q01 原始统计异常。"
    )
    clickhouse_risk_row = (
        f"| ClickHouse 时序完整性 | {completeness}；缺失/不可读：{missing_text} |"
        if route_evidence is not None
        else "| ClickHouse 时序完整性 | 输入不可用，未评价 |"
    )
    clickhouse_conclusion = (
        f"健康结论基于 ClickHouse 同窗核心遥测；{completeness}。"
        if route_evidence is not None
        else "ClickHouse 同窗核心遥测输入不可用，健康结论为未评价。"
    )
    slots = {
        "report_title": report.title,
        "report_metadata": f"**评估周期**：{report.request.period}\n\n**实际数据覆盖**：{_format_range(report.data_range)}",
        "overview_row": (
            f"| {_score_badge(report.score)} | {_status_badge(_health_status(report.score))} | "
            f"{_status_badge(risk_level)} | **{_format_percentage(report.coverage_ratio)}** | "
            f"{_status_badge(report.confidence, confidence=True)} |"
        ),
        "overall_assessment": clickhouse_overview,
        "key_telemetry_rows": "\n".join(_router_key_telemetry_rows(report, route_evidence)),
        "trend_sections": _router_trend_sections(report, evidence_available=route_evidence is not None),
        "anomaly_rows": "\n".join(anomaly_rows),
        "anomaly_analysis": anomaly_analysis,
        "risk_rows": "\n".join((
            f"| 异常严重度 | {_status_badge(str(report.risk.get('severity') or _severity_from_score(report.score)))} |",
            "| 健康评分口径 | ClickHouse 同窗核心遥测 |",
            clickhouse_risk_row,
            f"| 数据完整性 | {_escape_route_evidence(report.risk.get('data_completeness'))} |",
            f"| **综合风险** | {_status_badge(risk_level)} |",
        )),
        "recommendation_rows": "\n".join(
            f"{index}. {value}"
            for index, value in enumerate(
                _specialized_recommendations(report, scope="星载路由", risk_level=risk_level), start=1
            )
        ),
        "conclusion_card": f"综合风险 {_status_badge(risk_level)}；{clickhouse_conclusion}",
        "confidence_standard": _confidence_standard_section(report),
    }
    return render_presentation(load_presentation("route_status"), slots)


def render_subsystem_status_report(report: ReportModel) -> str:
    """按分系统运行状态报告模板的固定六部分渲染。"""

    if is_thermal_scope(report.request.scope):
        return _render_thermal_presentation(report)
    if is_measurement_scope(report.request.scope):
        return _render_measurement_presentation(report)
    if is_router_scope(report.request.scope):
        return _render_router_presentation(report)

    lines = [
        f"# {report.title}",
        "",
        f"> 评估周期：{report.request.period}",
        f"> 数据范围：{_format_range(report.data_range)}",
        f"> 原始数据：{report.source_path}",
        "",
        "## 一、总体健康状态",
        "",
        "| 指标 | 结果 |",
        "|---|---|",
        f"| 健康评分 | {_score_text(report.score)} |",
        f"| 风险等级 | {report.risk.get('risk_level', '数据不足')} |",
        f"| 数据覆盖率 | {report.coverage_ratio:.1f}% |",
        f"| 评分置信度 | {report.confidence} |",
        "",
        "## 二、关键遥测项总结",
        "",
        "| 参数名称 | 遥测代号 | 分类 | 样本数 | 正常数 | 异常数 | 正常比例 | 状态 |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    rows = list(_assessment_rows(report))
    lines.extend(rows or ["| 暂无可展示指标 | - | - | - | - | - | - | 未评价 |"])
    lines.extend(["", "## 三、状态变化趋势", ""])
    if report.charts:
        for chart in report.charts:
            lines.extend([f"![{chart['caption']}]({chart['relative_path']})", ""])
    else:
        lines.extend(["当前原始数据未提供可绘制的连续时间序列或异常时间戳。", ""])

    lines.extend(["## 四、异常提醒与分析", ""])
    displayable_anomalies = [event for event in report.anomalies if event.get("code")]
    if displayable_anomalies:
        lines.extend(
            [
                "| 参数名称 | 遥测代号 | 异常类型 | 发生次数 | 原始时间 | 数据来源 |",
                "|---|---|---|---:|---|---|",
            ]
        )
        for event in displayable_anomalies:
            timestamps = ", ".join(event.get("timestamps", [])[:3]) or "未提供"
            lines.append(
                f"| {event.get('name')} | {event.get('code')} | {event.get('type', '异常')} | "
                f"{event.get('count', 0)} | {timestamps} | {event.get('source_path', '原始结果')} |"
            )
    else:
        lines.append("未发现具备遥测代号和来源记录的异常事件。")

    lines.extend(["", "## 五、风险评估", "", "| 维度 | 评估 |", "|---|---|"])
    for label, key in (
        ("异常严重度", "severity"),
        ("持续性", "duration"),
        ("影响范围", "impact"),
        ("数据完整性", "data_completeness"),
    ):
        lines.append(f"| {label} | {report.risk.get(key, '未评价')} |")

    lines.extend(["", "## 六、建议与结论", ""])
    if report.risk.get("risk_level") == "数据不足":
        lines.append("- 请甘德补充可评价遥测样本及对应状态判读规则后再进行评分。")
    elif report.risk.get("risk_level") == "严重异常":
        lines.append("- 建议地面优先复核表中需排查指标的原始遥测和相关分系统状态。")
    else:
        lines.append("- 建议按既定周期继续观测关键遥测的变化趋势。")
    for conclusion in report.conclusions:
        lines.append(f"- {conclusion}。")
    lines.extend(["", _confidence_standard_section(report)])
    return "\n".join(lines).rstrip() + "\n"


def render_data_insufficiency_notice(report: ReportModel) -> str:
    """Render a non-scored notification when the semantic evidence gate fails."""
    gate = report.quality_gate
    covered = gate.get("covered_critical_metric_count", 0)
    critical = gate.get("critical_metric_count", 0)
    min_samples = gate.get("minimum_samples_per_series", 3)
    samples_pass = covered == critical
    lines = [
        f"# {report.request.scope or '分系统'}运行状态数据不足通知",
        "",
        "> 本次数据不满足健康评分报告的证据门槛，未生成正式健康评分报告。",
        f"> 评估周期：{report.request.period}",
        f"> 数据范围：{_format_range(report.data_range)}",
        f"> 原始数据：{report.source_path}",
        "",
        "## 数据质量门禁",
        "",
        "| 条件 | 实际值 | 门槛 | 结果 |",
        "|---|---:|---:|---|",
        f"| 关键指标覆盖率 | {gate.get('key_metric_coverage', 0.0):.1f}% | — | — |",
        f"| 最低单序列样本数 | {covered}/{critical} 项达标 | ≥ {min_samples} | {'通过' if samples_pass else '不足'} |",
        "",
        "## 待补充与核验",
        "",
    ]
    lines.extend(f"- {reason}" for reason in gate.get("reasons", []))
    if report.risk.get("risk_level") == "待核验风险":
        lines.extend(
            [
                "",
                "| 风险维度 | 评估 |",
                "|---|---|",
                "| 风险状态 | 待核验风险 |",
                "| 异常严重度 | 待核验 |",
                "| 处置 | 原始数据已出现异常事件，但当前证据不足以判读；请优先复核事件时间点和补充连续遥测。 |",
            ]
        )
    lines.extend(
        [
            "",
            "请甘德补齐关键遥测、连续时序和请求时间范围内的实际数据后重新发起评估。",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"
