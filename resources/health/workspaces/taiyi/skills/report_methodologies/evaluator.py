"""可追溯的遥测判读和评分。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Set

from .confidence import confidence_from_coverage
from .models import MetricAssessment, TelemetryMetric


@dataclass(frozen=True)
class EvaluationRule:
    kind: str
    source: str
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    normal_values: Optional[Set[str]] = None
    abnormal_values: Optional[Set[str]] = None
    allowed_values: Optional[Set[str]] = None


def _as_float(value: str) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _evaluate_count(value: str, count: int, rule: EvaluationRule) -> tuple[int, int]:
    if rule.kind == "range":
        number = _as_float(value)
        if number is None or rule.minimum is None or rule.maximum is None:
            return 0, 0
        return (count, 0) if rule.minimum <= number <= rule.maximum else (0, count)
    if rule.kind == "discrete":
        # Q01 有时只给出“野值/高于阈值”等事件桶，未给出真实状态码。
        # 这类记录可用于异常提醒，却不能被当作“非异常值”计为正常。
        if value in {"野值", "异常", "高于阈值", "低于阈值"}:
            return 0, 0
        if rule.allowed_values is not None and value not in rule.allowed_values:
            return 0, 0
        if rule.abnormal_values is not None:
            return (0, count) if value in rule.abnormal_values else (count, 0)
        if rule.normal_values is not None:
            return (count, 0) if value in rule.normal_values else (0, count)
    return 0, 0


def evaluate_metrics(
    metrics: Iterable[TelemetryMetric], rules: Dict[str, EvaluationRule]
) -> list[MetricAssessment]:
    """按规则评估每个指标；没有规则或有效样本时不计分。"""

    assessments: list[MetricAssessment] = []
    for metric in metrics:
        total_count = sum(metric.value_counts.values())
        rule = rules.get(metric.code or "")
        if rule is None:
            assessments.append(
                MetricAssessment(
                    metric=metric,
                    status="未评价",
                    assessment_state="no_rule",
                    sample_count=total_count,
                    normal_count=0,
                    abnormal_count=0,
                    normal_ratio=None,
                    rule_source=None,
                    unclassified_count=total_count,
                    message="缺少经确认的判据，未参与评分。",
                )
            )
            continue

        normal_count = 0
        abnormal_count = 0
        for value, count in metric.value_counts.items():
            normal, abnormal = _evaluate_count(value, count, rule)
            normal_count += normal
            abnormal_count += abnormal
        sample_count = normal_count + abnormal_count
        unclassified_count = max(total_count - sample_count, 0)
        if sample_count == 0:
            assessments.append(
                MetricAssessment(
                    metric=metric,
                    status="未评价",
                    assessment_state="missing_samples",
                    sample_count=total_count,
                    normal_count=0,
                    abnormal_count=0,
                    normal_ratio=None,
                    rule_source=rule.source,
                    unclassified_count=unclassified_count,
                    message="未取得可按该判据评价的样本。",
                )
            )
            continue
        if unclassified_count:
            assessments.append(
                MetricAssessment(
                    metric=metric,
                    status="未评价",
                    assessment_state="decode_unverified",
                    sample_count=total_count,
                    normal_count=0,
                    abnormal_count=0,
                    normal_ratio=None,
                    rule_source=rule.source,
                    unclassified_count=total_count,
                    message="存在判据集合以外的值，未参与自动状态确认。",
                )
            )
            continue

        normal_ratio = round(normal_count / sample_count * 100, 1)
        if abnormal_count == 0:
            status, severity = "正常", None
        elif normal_ratio >= 95:
            status, severity = "提示", "低"
        elif normal_ratio >= 75:
            status, severity = "需关注", "中"
        else:
            status, severity = "需排查", "高"
        assessments.append(
            MetricAssessment(
                metric=metric,
                status=status,
                assessment_state="evaluated",
                sample_count=sample_count,
                normal_count=normal_count,
                abnormal_count=abnormal_count,
                normal_ratio=normal_ratio,
                rule_source=rule.source,
                unclassified_count=0,
                severity=severity,
            )
        )
    return assessments


def calculate_health(assessments: Iterable[MetricAssessment]) -> Dict[str, object]:
    """仅由已评价指标加权计算健康分和置信度。"""

    all_assessments = list(assessments)
    evaluated = [item for item in all_assessments if item.assessment_state == "evaluated"]
    coverage_ratio = (
        round(len(evaluated) / len(all_assessments) * 100, 1) if all_assessments else 0.0
    )
    if not evaluated:
        return {
            "score": None,
            "coverage_ratio": coverage_ratio,
            "confidence": "未评价",
            "risk_level": "数据不足",
        }
    score = round(
        sum(item.normal_ratio or 0.0 for item in evaluated) / len(evaluated), 1
    )
    confidence = confidence_from_coverage(score, coverage_ratio)
    # v2.2: 风险等级改为分值区间映射（低≥70 / 中50～69 / 高≤49）
    if score >= 70:
        risk_level = "低"
    elif score >= 50:
        risk_level = "中"
    else:
        risk_level = "高"
    return {
        "score": score,
        "coverage_ratio": coverage_ratio,
        "confidence": confidence,
        "risk_level": risk_level,
    }
