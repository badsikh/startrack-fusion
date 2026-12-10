"""报告方法论注册表。

此处只描述“能做什么”，不承担任何数据读取或自然语言路由职责。
"""

from __future__ import annotations

from typing import Dict, List

from .models import MethodDefinition


class UnknownMethodError(ValueError):
    """请求的方法论不存在。"""


class MethodNotAvailableError(RuntimeError):
    """方法论已预留，但内容尚未实现。"""


_METHODS: Dict[str, MethodDefinition] = {
    "subsystem_status_report": MethodDefinition(
        method_id="subsystem_status_report",
        report_name="分系统运行状态报告",
        required_scope="subsystem",
        description="指定能源、热控、姿轨控、测传或星载路由的状态评估。",
        available=True,
    ),
    "spacecraft_status_report": MethodDefinition(
        method_id="spacecraft_status_report",
        report_name="整星状态报告",
        required_scope="spacecraft",
        description="基于全系统状态信息的整星运行状态评估。",
        available=False,
    ),
    "spacecraft_anomaly_report": MethodDefinition(
        method_id="spacecraft_anomaly_report",
        report_name="整星异常报告",
        required_scope="spacecraft",
        description="面向跨分系统异常归因、关联和风险的整星报告。",
        available=False,
    ),
    "specialist_analysis_report": MethodDefinition(
        method_id="specialist_analysis_report",
        report_name="专业任务分析报告",
        required_scope="specialist",
        description="面向电池、太阳翼、动量轮等专项方法论的分析报告。",
        available=False,
    ),
}


def list_methods() -> List[MethodDefinition]:
    """按稳定顺序列出全部方法论，包括预留项。"""

    return list(_METHODS.values())


def get_method(method_id: str, *, require_available: bool = False) -> MethodDefinition:
    """返回方法论定义；需要执行时拒绝尚未实现的方法。"""

    try:
        method = _METHODS[method_id]
    except KeyError as exc:
        raise UnknownMethodError(f"未知报告方法论: {method_id}") from exc
    if require_available and not method.available:
        raise MethodNotAvailableError(f"报告方法论尚未实现: {method.report_name}")
    return method
