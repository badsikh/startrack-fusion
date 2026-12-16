"""从分系统 Markdown 模板读取可由报告方法论消费的参数定义。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Tuple

from .assessment_rule_registry import AssessmentParameter, load_assessment_rule_registry


_TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates" / "subsystem_status_reports"
_THERMAL_SCOPE_ALIASES = frozenset(("热控", "热控系统", "热控分系统"))
_MEASUREMENT_SCOPE_ALIASES = frozenset(("测传", "测传系统", "测传分系统"))
_ROUTER_SCOPE_ALIASES = frozenset(("星载路由", "星载路由系统", "星载路由分系统"))
_THERMAL_TEMPLATE_PATH = _TEMPLATE_DIR / "热控系统_状态评估报告模板.md"
_MEASUREMENT_TEMPLATE_PATH = _TEMPLATE_DIR / "测传系统_状态评估报告模板.md"
_ROUTER_TEMPLATE_PATH = _TEMPLATE_DIR / "星载路由系统_状态评估报告模板.md"
_TEMPLATE_BY_SCOPE = {
    "能源系统": _TEMPLATE_DIR / "能源系统_状态评估报告模板.md",
    "热控系统": _THERMAL_TEMPLATE_PATH,
    "姿轨控系统": _TEMPLATE_DIR / "姿轨控系统_状态评估报告模板.md",
    "测传系统": _TEMPLATE_DIR / "测传系统_状态评估报告模板.md",
    "星载路由系统": _ROUTER_TEMPLATE_PATH,
}
_SCOPE_CANONICAL = {
    "电源控制系统": "能源系统",
    "热控分系统": "热控系统",
    "热控": "热控系统",
    "姿轨控": "姿轨控系统",
    "测传分系统": "测传系统",
    "星载路由": "星载路由系统",
    "星载路由系统": "星载路由系统",
    "星载路由分系统": "星载路由系统",
}
_TEMPLATE_CODE = re.compile(r"\bTM[A-Za-z][A-Za-z0-9_]*\b")

@dataclass(frozen=True)
class TemplateParameter:
    """分系统专属模板中声明的单个遥测参数。"""

    name: str
    code: str
    category: str
    minimum: float
    maximum: float


@dataclass(frozen=True)
class MeasurementTemplateParameter:
    """测传专属模板中声明的离散状态遥测参数。"""

    name: str
    code: str
    category: str


def is_thermal_scope(scope: str | None) -> bool:
    return scope in _THERMAL_SCOPE_ALIASES


def is_measurement_scope(scope: str | None) -> bool:
    return scope in _MEASUREMENT_SCOPE_ALIASES


def is_router_scope(scope: str | None) -> bool:
    return scope in _ROUTER_SCOPE_ALIASES


def canonical_scope(scope: str) -> str:
    """Return the stable display/storage name for a supported scope alias."""

    return _SCOPE_CANONICAL.get(scope, scope)


@lru_cache(maxsize=None)
def template_codes_for_scope(scope: str) -> frozenset[str]:
    """Return the scope whitelist; status-assessment scopes use the registry."""

    normalized_scope = canonical_scope(scope)
    if is_thermal_scope(normalized_scope):
        return frozenset(
            parameter.code
            for parameter in load_assessment_rule_registry("SCS-01-01").parameters("thermal")
        )
    if is_measurement_scope(normalized_scope):
        return frozenset(
            parameter.code
            for parameter in load_assessment_rule_registry("SCS-01-01").parameters("measurement")
        )
    if is_router_scope(normalized_scope):
        return frozenset(
            parameter.code
            for parameter in load_assessment_rule_registry("SCS-01-01").parameters("router")
        )
    template_path = _TEMPLATE_BY_SCOPE.get(normalized_scope)
    if template_path is None:
        raise ValueError(f"未配置状态评估模板的分系统: {scope}")
    return frozenset(_TEMPLATE_CODE.findall(template_path.read_text(encoding="utf-8")))


@lru_cache(maxsize=None)
def thermal_template_parameters(satellite: str = "SCS-01-01") -> Tuple[TemplateParameter, ...]:
    """Return thermal report adapters from the Taiyi registry, never template rows."""

    return tuple(
        TemplateParameter(
            name=parameter.name,
            code=parameter.code,
            category=parameter.category or "热控",
            minimum=float(parameter.minimum),
            maximum=float(parameter.maximum),
        )
        for parameter in load_assessment_rule_registry(satellite).parameters("thermal")
    )


@lru_cache(maxsize=None)
def measurement_template_parameters(
    satellite: str = "SCS-01-01",
) -> Tuple[MeasurementTemplateParameter, ...]:
    """Return measurement report adapters from the Taiyi registry, never template rows."""

    return tuple(
        MeasurementTemplateParameter(
            name=parameter.name,
            code=parameter.code,
            category=parameter.category or "测传",
        )
        for parameter in load_assessment_rule_registry(satellite).parameters("measurement")
    )


@lru_cache(maxsize=None)
def router_template_parameters(
    satellite: str = "SCS-01-01",
) -> Tuple[AssessmentParameter, ...]:
    """Return router report parameters from the registry, never template rows."""

    return tuple(load_assessment_rule_registry(satellite).parameters("router"))
