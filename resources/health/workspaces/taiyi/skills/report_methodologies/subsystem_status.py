"""分系统运行状态报告方法论。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .charts import generate_charts
from .evaluator import calculate_health, evaluate_metrics
from .models import NormalizedTelemetryData, ReportModel, ReportRequest
from .parameter_registry import load_parameter_definitions
from .quality_gate import evaluate_quality_gate


def analyze_subsystem_status(
    telemetry: NormalizedTelemetryData,
    request: ReportRequest,
    *,
    config_path: str | Path | None,
    assets_dir: str | Path,
) -> ReportModel:
    """从指定分系统的标准化数据生成可渲染报告模型。"""

    definitions = load_parameter_definitions(config_path)
    rules = {}
    for metric in telemetry.metrics:
        definition = definitions.get(metric.code or "")
        if definition:
            metric.category = definition.category
            rules[definition.code] = definition.rule

    # “关键遥测项总结”只展示参数注册表中明确纳入方法论的指标；
    # 其他原始字段仍可在异常提醒中保留证据，但不能伪装成已评估关键项。
    registered_metrics = [
        metric for metric in telemetry.metrics if metric.code and metric.code in definitions
    ]
    assessments = evaluate_metrics(registered_metrics, rules)
    health = calculate_health(assessments)
    quality_gate = evaluate_quality_gate(telemetry)
    charts = generate_charts(
        telemetry.metrics, telemetry.anomalies, assets_dir, scope=request.scope
    )
    scope = request.scope or telemetry.scope or "未指定分系统"
    display_scope = scope[:-2] if scope.endswith("系统") else scope
    conclusions = []
    if not any(metric.samples for metric in telemetry.metrics):
        conclusions.append("未返回连续时间序列")
    if not telemetry.metrics:
        conclusions.append("未找到该分系统可用于评估的遥测指标")
    if health["score"] is None:
        conclusions.append("没有可按已确认判据评价的指标，健康评分为未评价")

    evaluated = [item for item in assessments if item.assessment_state == "evaluated"]
    # 即使个别状态桶可计算，只要语义门禁未通过，整体仍不能完成健康判读。
    pending_verification = bool(telemetry.anomalies) and (
        not evaluated or not quality_gate["passed"]
    )
    risk = {
        "risk_level": "待核验风险" if pending_verification else health["risk_level"],
        "severity": (
            "待核验"
            if pending_verification
            else max((item.severity for item in assessments if item.severity), default="无")
        ),
        "duration": "待连续时间序列评估" if not any(metric.samples for metric in telemetry.metrics) else "已基于序列样本评估",
        "impact": "仅限指定分系统；未做跨系统归因",
        "data_completeness": f"{health['coverage_ratio']}% 指标具备可用判据和样本",
    }
    return ReportModel(
        request=request,
        title=f"{display_scope}分系统运行状态评估报告",
        data_range=telemetry.data_range,
        source_path=telemetry.source_path,
        metrics=telemetry.metrics,
        assessments=assessments,
        charts=charts,
        anomalies=telemetry.anomalies,
        risk=risk,
        score=health["score"],
        coverage_ratio=health["coverage_ratio"],
        confidence=health["confidence"],
        conclusions=conclusions,
        quality_gate=quality_gate,
    )
