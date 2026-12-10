"""参数注册与配置判据加载。

注册表只列出可以安全判读的离散状态；其余遥测即使存在也保留为
“未评价”，避免由模型或通用常识猜测正常条件。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

import yaml

from .evaluator import EvaluationRule
from .subsystem_templates import thermal_template_parameters


@dataclass(frozen=True)
class ParameterDefinition:
    code: str
    category: str
    rule: EvaluationRule
    weight: float = 1.0
    trend: str = "auto"


_EXPLICIT_DISCRETE_RULES: Dict[str, ParameterDefinition] = {
    "TMK7705": ParameterDefinition(
        code="TMK7705",
        category="姿态模式与状态",
        rule=EvaluationRule(
            kind="discrete",
            abnormal_values={"255"},
            source="yaml:kwargs.translation",
        ),
    ),
    "TMK4011": ParameterDefinition(
        code="TMK4011",
        category="姿态模式与状态",
        rule=EvaluationRule(
            kind="discrete",
            abnormal_values={"1"},
            source="yaml:kwargs.translation",
        ),
    ),
    "TMK4014": ParameterDefinition(
        code="TMK4014",
        category="姿态模式与状态",
        rule=EvaluationRule(
            kind="discrete",
            abnormal_values={"1"},
            source="yaml:kwargs.translation",
        ),
    ),
    "TMK4023": ParameterDefinition(
        code="TMK4023",
        category="陀螺与星敏状态",
        rule=EvaluationRule(
            kind="discrete",
            normal_values={"255"},
            source="yaml:kwargs.translation",
        ),
    ),
    "TMK4027": ParameterDefinition(
        code="TMK4027",
        category="陀螺与星敏状态",
        rule=EvaluationRule(
            kind="discrete",
            normal_values={"255"},
            source="yaml:kwargs.translation",
        ),
    ),
    **{
        code: ParameterDefinition(
            code=code,
            category="磁强计与反作用飞轮状态",
            rule=EvaluationRule(
                kind="discrete",
                normal_values={"1"},
                source="yaml:kwargs.translation",
            ),
        )
        for code in ("TMK4314", "TMK4315", "TMK4316", "TMK4317")
    },
}


_CRITICAL_CODES_BY_SCOPE = {
    "姿轨控系统": frozenset(_EXPLICIT_DISCRETE_RULES),
    "姿轨控": frozenset(_EXPLICIT_DISCRETE_RULES),
}


def _thermal_definitions() -> Dict[str, ParameterDefinition]:
    """Build thermal range rules from Taiyi's versioned assessment registry."""

    return {
        parameter.code: ParameterDefinition(
            code=parameter.code,
            category=parameter.category,
            rule=EvaluationRule(
                kind="range",
                minimum=parameter.minimum,
                maximum=parameter.maximum,
                source="registry:SCS-01-01/thermal",
            ),
        )
        for parameter in thermal_template_parameters()
    }


def _energy_definitions() -> Dict[str, ParameterDefinition]:
    """Build energy range rules from the energy subsystem template."""
    _ENERGY_TEMPLATE_RANGES = {
        "TMD003": ("太阳阵A电压遥测", "能源供电监测", 0.608, 49.538),
        "TMD004": ("太阳阵B电压遥测", "能源供电监测", 1.020, 49.194),
        "TMD005": ("太阳阵C电压遥测", "能源供电监测", 1.058, 49.154),
        "TMD006": ("太阳阵D电压遥测", "能源供电监测", -0.567, 50.264),
        "TMD007": ("太阳阵E电压遥测", "能源供电监测", -0.357, 50.468),
        "TMD008": ("太阳阵F电压遥测", "能源供电监测", -0.378, 50.432),
        "TMD009": ("太阳阵总电流遥测", "能源供电监测", 0.146, 47.230),
        "TMD010": ("太阳阵A电流遥测", "能源供电监测", 0.014, 10.092),
        "TMD011": ("太阳阵B电流遥测", "能源供电监测", 0.022, 10.098),
        "TMD012": ("太阳阵C电流遥测", "能源供电监测", 0.024, 10.098),
        "TMD013": ("太阳阵D电流遥测", "能源供电监测", 0.013, 10.084),
        "TMD014": ("太阳阵E电流遥测", "能源供电监测", 0.044, 10.166),
        "TMD015": ("太阳阵F电流遥测", "能源供电监测", 0.028, 10.050),
        "TMD016": ("母线电压遥测", "能源供电监测", -0.547, 50.363),
        "TMD017": ("母线电流遥测", "能源供电监测", -0.323, 54.808),
        "TMD018": ("负载电流遥测", "能源供电监测", -0.034, 50.121),
        "TMD019": ("蓄电池电压遥测", "能源供电监测", -0.601, 50.384),
    }
    return {
        code: ParameterDefinition(
            code=code,
            category=category,
            rule=EvaluationRule(
                kind="range",
                minimum=minimum,
                maximum=maximum,
                source="template:能源系统_状态评估报告模板",
            ),
        )
        for code, (_name, category, minimum, maximum) in _ENERGY_TEMPLATE_RANGES.items()
    }


def get_critical_codes(scope: Optional[str]) -> frozenset[str]:
    """Return the reviewed key-indicator baseline for a report scope."""
    if scope in _CRITICAL_CODES_BY_SCOPE:
        return _CRITICAL_CODES_BY_SCOPE[scope]
    if scope in ("能源系统", "能源分系统"):
        return frozenset(_energy_definitions())
    return frozenset()


def _name_to_code(config: Dict[str, Any]) -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for section in ("apid_info", "module_info"):
        for entries in config.get(section, {}).values():
            if not isinstance(entries, dict):
                continue
            for name, code in entries.items():
                if isinstance(name, str) and isinstance(code, str):
                    mapping.setdefault(name, code)
    return mapping


def load_parameter_definitions(
    config_path: str | Path | None,
) -> Dict[str, ParameterDefinition]:
    """加载 YAML 阈值与已审定离散规则，返回按遥测代号索引的注册表。"""

    definitions = {**_EXPLICIT_DISCRETE_RULES, **_thermal_definitions(), **_energy_definitions()}
    if config_path is None:
        return definitions
    path = Path(config_path)
    with path.open(encoding="utf-8") as source:
        config = yaml.safe_load(source) or {}
    thresholds = config.get("kwargs", {}).get("thresholds", {})
    for name, threshold in thresholds.items():
        if not isinstance(threshold, dict):
            continue
        code = _name_to_code(config).get(name)
        minimum, maximum = threshold.get("min"), threshold.get("max")
        if code is None or not isinstance(minimum, (int, float)) or not isinstance(maximum, (int, float)):
            continue
        definitions.setdefault(
            code,
            ParameterDefinition(
                code=code,
                category="资源与环境监测",
                rule=EvaluationRule(
                    kind="range",
                    minimum=float(minimum),
                    maximum=float(maximum),
                    source="yaml:kwargs.thresholds",
                ),
            ),
        )
    return definitions
