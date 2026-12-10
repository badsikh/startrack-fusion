"""评分置信度的共享政策和报告覆盖率口径。"""

from __future__ import annotations

import math


THERMAL_COVERAGE_DEFINITION = (
    "有效连续时段占比：请求评估时间窗内，具备有效连续遥测的实际时间跨度占比。"
)
MEASUREMENT_COVERAGE_DEFINITION = (
    "达到最小样本量的可评价关键项占比：达到每序列最小样本量且可评价的关键遥测项，"
    "占注册关键遥测项总数的比例。"
)
GENERIC_COVERAGE_DEFINITION = (
    "已按权威规则评价指标占比：已按权威规则完成评价的指标，"
    "占全部纳入评估指标的比例。"
)


def confidence_from_coverage(
    score: float | None, coverage_ratio: float
) -> str:
    """Return the policy confidence level without changing the health score."""

    if score is None or not math.isfinite(score) or not math.isfinite(coverage_ratio):
        return "未评价"
    if coverage_ratio < 50:
        return "低"
    if coverage_ratio < 80:
        return "中"
    return "高"


def coverage_definition(scope: str | None) -> str:
    """Return the coverage evidence definition for a report scope."""

    normalized_scope = (scope or "").strip()
    if "热控" in normalized_scope:
        return THERMAL_COVERAGE_DEFINITION
    if "测传" in normalized_scope or "测控" in normalized_scope:
        return MEASUREMENT_COVERAGE_DEFINITION
    return GENERIC_COVERAGE_DEFINITION
