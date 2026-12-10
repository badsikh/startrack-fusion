"""报告写入前的结构和证据链质量门禁。"""

from __future__ import annotations

from pathlib import Path
import re
from typing import List

from .models import ReportModel


_REQUIRED_SECTIONS = (
    "一、总体健康状态",
    "二、关键遥测项总结",
    "三、状态变化趋势",
    "四、异常提醒与分析",
    "五、风险评估",
    "六、建议与结论",
)
_APPROVED_SECTION_ICONS = {
    "一、总体健康状态": "📊",
    "二、关键遥测项总结": "📋",
    "三、状态变化趋势": "📈",
    "四、异常提醒与分析": "⚠️",
    "五、风险评估": "🛡️",
    "六、建议与结论": "✅",
}
_FORBIDDEN_TERMS = ("UNKNOWN", "config_explicit", "config_inverse")
_MEASUREMENT_UNCOVERED_TEXT = "判据未覆盖／未评价"
_PRESENTATION_LEAKS = ("模板版本", "输出原则", "数据来源", "<!--", "LLM", "Agent")
_UNRESOLVED_SLOT_RE = re.compile(r"\{[^{}]+\}")


def _has_required_section(markdown: str, section: str) -> bool:
    """Accept only the exact plain or approved-icon heading for a section."""
    headings = {
        f"## {section}",
        f"## {_APPROVED_SECTION_ICONS[section]} {section}",
    }
    return any(line in headings for line in markdown.splitlines())


def validate_report(report: ReportModel, markdown: str, assets_dir: str | Path) -> List[str]:
    """返回问题列表；空列表才允许把报告作为正式产物写出。"""

    issues: List[str] = []
    for section in _REQUIRED_SECTIONS:
        if not _has_required_section(markdown, section):
            issues.append(f"缺少报告章节: {section}")
    wording_checked_markdown = markdown.replace(_MEASUREMENT_UNCOVERED_TEXT, "")
    for term in _FORBIDDEN_TERMS:
        if term in markdown:
            issues.append(f"报告包含内部术语: {term}")
    if "判据未覆盖" in wording_checked_markdown:
        issues.append("报告包含非规范的判据未覆盖文本")
    for marker in _PRESENTATION_LEAKS:
        if marker in markdown:
            issues.append(f"报告包含展示模板内部文本: {marker}")
    if _UNRESOLVED_SLOT_RE.search(markdown):
        issues.append("报告包含未解析展示槽位")
    if report.score is not None and not report.assessments:
        issues.append("没有可评价指标却给出健康评分")
    if report.score is None:
        if "| 健康评分 | 未评价 |" not in markdown and "未评价" not in markdown:
            issues.append("未评价报告未明确标注健康评分状态")
    if report.quality_gate and not report.quality_gate.get("passed"):
        if report.score is not None:
            issues.append(f"语义质量门禁未通过却给出健康评分 {report.score}，评分与数据充分性矛盾")
    asset_path = Path(assets_dir)
    for chart in report.charts:
        filename = chart.get("filename")
        relative_path = chart.get("relative_path")
        if not filename or not (asset_path / filename).is_file():
            issues.append(f"趋势图不存在: {filename or '未命名'}")
        reference = chart.get("public_url") or relative_path
        if reference and reference not in markdown:
            issues.append(f"趋势图未被报告引用: {reference}")
    return issues
