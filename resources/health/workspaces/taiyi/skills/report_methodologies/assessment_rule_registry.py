"""Versioned engineering rules for Taiyi status assessments."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import re
from types import MappingProxyType
from typing import Any, Mapping, Sequence

import yaml


RULE_SCHEMA = "taiyi_assessment_rules_v1"
DEFAULT_RULES_PATH = Path(__file__).with_name("rules") / "santi_01_assessment_rules.yaml"
_TELEMETRY_CODE_RE = re.compile(r"^TM[A-Za-z][A-Za-z0-9_]*$")


class AssessmentRuleRegistryError(ValueError):
    """Raised when a satellite rule profile is missing or invalid."""


@dataclass(frozen=True)
class AssessmentParameter:
    code: str
    name: str
    system: str | None = None
    category: str | None = None
    minimum: float | None = None
    maximum: float | None = None


@dataclass(frozen=True)
class DiscreteRule:
    code: str
    value_domain: str
    normal_values: frozenset[str]
    abnormal_values: frozenset[str]
    display: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "display", MappingProxyType(dict(self.display)))

    def classify(self, value: object) -> str | None:
        token = str(value)
        if token in self.normal_values:
            return "normal"
        if token in self.abnormal_values:
            return "abnormal"
        return None

    def criterion(self) -> str:
        def labels(values: frozenset[str]) -> str:
            return "、".join(
                f"{value}（{self.display[value]}）" if value in self.display else value
                for value in sorted(values)
            )

        return f"正常值：{labels(self.normal_values)}；异常值：{labels(self.abnormal_values)}"


@dataclass(frozen=True)
class BinRule:
    code: str
    value_domain: str
    bins: tuple[float, ...]
    labels: tuple[str, ...]

    def classify(self, value: object) -> str | None:
        if isinstance(value, bool):
            return None
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            return None
        if not isfinite(numeric_value):
            return None
        for index, (lower, upper) in enumerate(zip(self.bins, self.bins[1:])):
            if lower <= numeric_value < upper or (
                index == len(self.labels) - 1 and numeric_value == upper
            ):
                return "normal" if index == 0 else "abnormal"
        return None

    def criterion(self) -> str:
        ranges = []
        for index, (lower, upper) in enumerate(zip(self.bins, self.bins[1:])):
            closing = "］" if index == len(self.labels) - 1 else "）"
            ranges.append(f"{self.labels[index]}：［{lower:g}，{upper:g}{closing}")
        return "；".join(ranges)


AssessmentRule = DiscreteRule | BinRule


@dataclass(frozen=True)
class DisplayMapping:
    code: str
    values: Mapping[str, str]

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or not self.code.strip():
            raise AssessmentRuleRegistryError("展示映射缺少参数代号")
        if not isinstance(self.values, Mapping):
            raise AssessmentRuleRegistryError(f"参数 {self.code} 的展示映射非法")
        copied_values: dict[str, str] = {}
        for raw_value, label in self.values.items():
            if not isinstance(raw_value, str) or not raw_value.strip():
                raise AssessmentRuleRegistryError(f"参数 {self.code} 的展示映射存在空原始值")
            if not isinstance(label, str) or not label.strip():
                raise AssessmentRuleRegistryError(f"参数 {self.code} 的展示映射存在空标签")
            copied_values[raw_value] = label
        object.__setattr__(self, "values", MappingProxyType(copied_values))

    def label_for(self, value: object) -> str | None:
        return self.values.get(str(value))

    def classify_label(self, label: object) -> str | None:
        if set(self.values.values()) != {"正常", "异常"}:
            return None
        return {"正常": "normal", "异常": "abnormal"}.get(str(label))


@dataclass(frozen=True)
class ThermalHeaterLink:
    """The primary heater status telemetry associated with one temperature item."""

    autonomy_code: str
    switch_code: str


@dataclass(frozen=True)
class AssessmentRuleRegistry:
    satellite: str
    _parameters_by_scope: Mapping[str, tuple[AssessmentParameter, ...]]
    _rules_by_scope: Mapping[str, Mapping[str, AssessmentRule]]
    _display_mappings_by_scope: Mapping[str, Mapping[str, DisplayMapping]]
    _thermal_heater_links: Mapping[str, ThermalHeaterLink]

    def parameters(self, scope: str) -> Sequence[AssessmentParameter]:
        try:
            return self._parameters_by_scope[scope]
        except KeyError as exc:
            raise AssessmentRuleRegistryError(f"不支持的评估范围: {scope}") from exc

    def rule_for(self, code: str, *, scope: str) -> AssessmentRule | None:
        if scope not in self._parameters_by_scope:
            raise AssessmentRuleRegistryError(f"不支持的评估范围: {scope}")
        return self._rules_by_scope.get(scope, {}).get(code)

    def display_mapping_for(self, code: str, *, scope: str) -> DisplayMapping | None:
        if scope not in self._parameters_by_scope:
            raise AssessmentRuleRegistryError(f"不支持的评估范围: {scope}")
        return self._display_mappings_by_scope.get(scope, {}).get(code)

    def heater_link_for(self, code: str) -> ThermalHeaterLink | None:
        """Return the explicit primary-heater association for one thermal code."""

        return self._thermal_heater_links.get(code)


def _as_parameters(scope: str, payload: object) -> tuple[AssessmentParameter, ...]:
    if not isinstance(payload, list):
        raise AssessmentRuleRegistryError(f"评估范围 {scope} 缺少参数列表")
    result: list[AssessmentParameter] = []
    codes: set[str] = set()
    names: set[str] = set()
    for item in payload:
        if not isinstance(item, dict):
            raise AssessmentRuleRegistryError(f"评估范围 {scope} 存在非法参数定义")
        required_text: dict[str, str] = {}
        for field in ("code", "name"):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise AssessmentRuleRegistryError(
                    f"评估范围 {scope} 的参数字段 {field} 必须是非空字符串"
                )
            required_text[field] = value
        optional_text: dict[str, str | None] = {}
        for field in ("system", "category"):
            if field not in item:
                optional_text[field] = None
                continue
            value = item[field]
            if not isinstance(value, str) or not value.strip():
                raise AssessmentRuleRegistryError(
                    f"评估范围 {scope} 的参数字段 {field} 必须是非空字符串"
                )
            optional_text[field] = value
        code = required_text["code"]
        name = required_text["name"]
        if code in codes or name in names:
            raise AssessmentRuleRegistryError(f"评估范围 {scope} 存在重复参数: {code}/{name}")
        minimum, maximum = item.get("minimum"), item.get("maximum")
        if (minimum is None) != (maximum is None):
            raise AssessmentRuleRegistryError(f"参数 {code} 的范围上下限必须同时声明")
        if minimum is not None:
            if (
                isinstance(minimum, bool)
                or isinstance(maximum, bool)
                or not isinstance(minimum, (int, float))
                or not isinstance(maximum, (int, float))
            ):
                raise AssessmentRuleRegistryError(f"参数 {code} 的范围必须是数值")
            if not isfinite(minimum) or not isfinite(maximum):
                raise AssessmentRuleRegistryError(f"参数 {code} 的范围必须是有限数值")
            if minimum > maximum:
                raise AssessmentRuleRegistryError(f"参数 {code} 的范围下限不能大于上限")
        result.append(
            AssessmentParameter(
                code=code,
                name=name,
                system=optional_text["system"],
                category=optional_text["category"],
                minimum=float(minimum) if minimum is not None else None,
                maximum=float(maximum) if maximum is not None else None,
            )
        )
        codes.add(code)
        names.add(name)
    return tuple(result)


def _as_rules(payload: object) -> dict[str, AssessmentRule]:
    if not isinstance(payload, dict):
        raise AssessmentRuleRegistryError("判据注册表缺少 rules")
    rules: dict[str, AssessmentRule] = {}
    for raw_code, raw_rule in payload.items():
        code = str(raw_code)
        if not isinstance(raw_rule, dict):
            raise AssessmentRuleRegistryError(f"参数 {code} 的判据定义非法")
        kind = raw_rule.get("kind")
        if kind == "bin":
            domain = raw_rule.get("value_domain")
            if domain != "raw":
                raise AssessmentRuleRegistryError(f"参数 {code} 的 value_domain 非法")
            raw_bins = raw_rule.get("bins")
            raw_labels = raw_rule.get("labels")
            if not isinstance(raw_bins, list) or not isinstance(raw_labels, list):
                raise AssessmentRuleRegistryError(f"参数 {code} 的分箱和标签必须是列表")
            if len(raw_bins) < 2 or len(raw_labels) != len(raw_bins) - 1:
                raise AssessmentRuleRegistryError(f"参数 {code} 的分箱和标签数量不匹配")
            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                for value in raw_bins
            ):
                raise AssessmentRuleRegistryError(f"参数 {code} 的分箱必须是有限数值")
            bins = tuple(float(value) for value in raw_bins)
            if any(lower >= upper for lower, upper in zip(bins, bins[1:])):
                raise AssessmentRuleRegistryError(f"参数 {code} 的分箱必须严格递增")
            if not all(isinstance(label, str) and label.strip() for label in raw_labels):
                raise AssessmentRuleRegistryError(f"参数 {code} 的分箱标签必须是非空文本")
            rules[code] = BinRule(
                code=code,
                value_domain=domain,
                bins=bins,
                labels=tuple(raw_labels),
            )
            continue
        if kind != "discrete":
            raise AssessmentRuleRegistryError(f"参数 {code} 的判据类型非法")
        domain = raw_rule.get("value_domain")
        if domain not in {"raw", "display", "state_text"}:
            raise AssessmentRuleRegistryError(f"参数 {code} 的 value_domain 非法")
        raw_normal = raw_rule.get("normal_values", [])
        raw_abnormal = raw_rule.get("abnormal_values", [])
        if not isinstance(raw_normal, list) or not isinstance(raw_abnormal, list):
            raise AssessmentRuleRegistryError(f"参数 {code} 的正常/异常值必须是列表")
        if not all(
            isinstance(value, str) and value.strip()
            for value in [*raw_normal, *raw_abnormal]
        ):
            raise AssessmentRuleRegistryError(f"参数 {code} 的正常/异常值必须是非空文本")
        normal = frozenset(raw_normal)
        abnormal = frozenset(raw_abnormal)
        if not normal or normal & abnormal:
            raise AssessmentRuleRegistryError(f"参数 {code} 的正常/异常值集合非法")
        display = raw_rule.get("display", {})
        if not isinstance(display, dict):
            raise AssessmentRuleRegistryError(f"参数 {code} 的显示映射非法")
        if not all(
            isinstance(key, str)
            and key.strip()
            and isinstance(value, str)
            and value.strip()
            for key, value in display.items()
        ):
            raise AssessmentRuleRegistryError(f"参数 {code} 的显示映射必须是非空文本")
        rules[code] = DiscreteRule(
            code=code,
            value_domain=str(domain),
            normal_values=normal,
            abnormal_values=abnormal,
            display=dict(display),
        )
    return rules


def _as_display_mappings(
    payload: object,
    *,
    scope: str,
    parameter_codes: set[str],
) -> dict[str, DisplayMapping]:
    if not isinstance(payload, dict):
        raise AssessmentRuleRegistryError(f"评估范围 {scope} 缺少 display_mappings")
    mappings: dict[str, DisplayMapping] = {}
    for raw_code, raw_values in payload.items():
        code = str(raw_code).strip()
        if code not in parameter_codes:
            raise AssessmentRuleRegistryError(
                f"评估范围 {scope} 的展示映射包含未声明参数: {code}"
            )
        if not isinstance(raw_values, dict) or not raw_values:
            raise AssessmentRuleRegistryError(f"参数 {code} 的展示映射必须非空")
        mappings[code] = DisplayMapping(code=code, values=raw_values)
    return mappings


def _as_thermal_heater_links(
    payload: object, *, parameter_codes: set[str]
) -> Mapping[str, ThermalHeaterLink]:
    if not isinstance(payload, Mapping):
        raise AssessmentRuleRegistryError("热控评估范围缺少 heater_links")
    links: dict[str, ThermalHeaterLink] = {}
    for raw_code, raw_link in payload.items():
        code = str(raw_code).strip()
        if code not in parameter_codes:
            raise AssessmentRuleRegistryError(
                f"热控加热器关联包含未声明参数: {code}"
            )
        if not isinstance(raw_link, Mapping):
            raise AssessmentRuleRegistryError(f"热控参数 {code} 的加热器关联非法")
        autonomy_code = raw_link.get("autonomy_code")
        switch_code = raw_link.get("switch_code")
        if not all(
            isinstance(value, str) and _TELEMETRY_CODE_RE.fullmatch(value)
            for value in (autonomy_code, switch_code)
        ):
            raise AssessmentRuleRegistryError(
                f"热控参数 {code} 的加热器关联代号非法"
            )
        links[code] = ThermalHeaterLink(
            autonomy_code=autonomy_code,
            switch_code=switch_code,
        )
    missing_codes = sorted(parameter_codes - set(links))
    if missing_codes:
        raise AssessmentRuleRegistryError(
            "热控参数缺少主加热器关联: " + ", ".join(missing_codes)
        )
    return MappingProxyType(links)


def load_assessment_rule_registry(
    satellite: str,
    *,
    path: str | Path = DEFAULT_RULES_PATH,
) -> AssessmentRuleRegistry:
    """Load one validated satellite profile without consulting Gande configuration."""

    try:
        payload = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise AssessmentRuleRegistryError(f"无法读取太乙判据注册表: {path}") from exc
    if payload is None:
        payload = {}
    if not isinstance(payload, Mapping):
        raise AssessmentRuleRegistryError("判据注册表顶层必须是映射")
    if payload.get("schema_version") != RULE_SCHEMA:
        raise AssessmentRuleRegistryError("判据注册表 schema 不匹配")
    if payload.get("satellite") != satellite:
        raise AssessmentRuleRegistryError(f"不支持的卫星: {satellite}")
    scopes = payload.get("scopes")
    if not isinstance(scopes, dict):
        raise AssessmentRuleRegistryError("判据注册表缺少 scopes")
    parameters: dict[str, tuple[AssessmentParameter, ...]] = {}
    for scope, definition in scopes.items():
        if not isinstance(definition, dict):
            raise AssessmentRuleRegistryError(f"评估范围 {scope} 定义非法")
        parameters[scope] = _as_parameters(scope, definition.get("parameters"))
    if set(parameters) != {"whole_spacecraft", "measurement", "thermal", "router"}:
        raise AssessmentRuleRegistryError("判据注册表必须声明整星、测传、热控和路由范围")
    if any(parameter.minimum is None for parameter in parameters["thermal"]):
        raise AssessmentRuleRegistryError("热控参数必须声明数值范围")
    thermal_heater_links = _as_thermal_heater_links(
        scopes["thermal"].get("heater_links"),
        parameter_codes={parameter.code for parameter in parameters["thermal"]},
    )
    scoped_rules: dict[str, dict[str, AssessmentRule]] = {}
    scoped_display_mappings: dict[str, dict[str, DisplayMapping]] = {}
    for scope, definition in scopes.items():
        parameter_codes = {parameter.code for parameter in parameters[scope]}
        if "rules" in definition:
            rules_for_scope = _as_rules(definition["rules"])
            unknown_codes = set(rules_for_scope) - parameter_codes
            if unknown_codes:
                raise AssessmentRuleRegistryError(
                    f"评估范围 {scope} 的判据包含未声明参数: "
                    f"{', '.join(sorted(unknown_codes))}"
                )
            scoped_rules[scope] = rules_for_scope
        else:
            scoped_rules[scope] = {}
        if "display_mappings" in definition:
            scoped_display_mappings[scope] = _as_display_mappings(
                definition["display_mappings"],
                scope=scope,
                parameter_codes=parameter_codes,
            )
        elif scope == "whole_spacecraft":
            raise AssessmentRuleRegistryError("评估范围 whole_spacecraft 缺少 display_mappings")
        else:
            scoped_display_mappings[scope] = {}
    return AssessmentRuleRegistry(
        satellite=satellite,
        _parameters_by_scope=parameters,
        _rules_by_scope=scoped_rules,
        _display_mappings_by_scope=scoped_display_mappings,
        _thermal_heater_links=thermal_heater_links,
    )
