"""Versioned, output-only report presentation contracts.

This module is the seam between deterministic report models and Markdown layout
files.  It deliberately does not compute a score, resolve a criterion or
interpret telemetry; callers provide already-determined display values.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from typing import Any, Mapping, Sequence


_WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
_SLOT_RE = re.compile(r"\{([A-Za-z][\w]*)\}")
_RULE_SCHEMA_RE = re.compile(r"^schema_version:\s*([^\s#]+)", re.MULTILINE)
_RULES_PATH = _WORKSPACE_ROOT / "skills/report_methodologies/rules/santi_01_assessment_rules.yaml"
_FORBIDDEN_TEMPLATE_MARKERS = (
    "数据来源",
    "输出原则",
    "模板版本",
    "仅用于生成",
    "禁止输出",
    "LLM",
    "Agent",
    "<!--",
)


class PresentationContractError(ValueError):
    """Raised when a report layout cannot safely become a deliverable."""


@dataclass(frozen=True)
class Presentation:
    """A versioned Markdown layout and its delivery-time provenance."""

    template_id: str
    version: str
    path: Path
    source: str
    sha256: str
    display_labels: Mapping[str, str | tuple[str, ...]]


_PRESENTATIONS: dict[str, tuple[str, str]] = {
    "thermal_status": (
        "templates/subsystem_status_reports/热控系统_状态评估报告模板.md",
        "v3.0",
    ),
    "measurement_status": (
        "templates/subsystem_status_reports/测传系统_状态评估报告模板.md",
        "v3.0",
    ),
    "route_status": (
        "templates/subsystem_status_reports/星载路由系统_状态评估报告模板.md",
        "v1.0",
    ),
    "whole_spacecraft_status": (
        "templates/system_status_reports/整星状态概览报告模板.md",
        "v2.0",
    ),
    "battery_balance": (
        "templates/specialist_diagnostic_reports/蓄电池平衡专科诊断报告模板.md",
        "v3.0",
    ),
}

_PROMPTS: dict[str, tuple[str, str]] = {
    "thermal_status": ("prompt/thermal_status.instructions.md", "v1"),
    "measurement_status": ("prompt/measurement_status.instructions.md", "v1"),
    "whole_spacecraft_status": ("prompt/whole_spacecraft_status.instructions.md", "v1"),
}

_DISPLAY_LABELS: dict[str, dict[str, str | tuple[str, ...]]] = {
    "battery_balance": {
        "subtitle": "蓄电池平衡诊断",
        "metadata_labels": ("卫星名称", "请求时间", "实际数据覆盖", "样本量", "自然日覆盖", "缺失采样日", "诊断类型", "数据语义"),
        "kpi_labels": ("平均净电流", "充电盈余样本占比", "蓄电池电压范围", "最大充电倍率", "最大放电深度"),
        "footer": "评估边界：仅代表实际数据覆盖段的充放电能量收支评估。",
    },
}


def load_presentation(
    template_id: str,
    *,
    path: str | Path | None = None,
    version: str | None = None,
    display_labels: Mapping[str, str | tuple[str, ...]] | None = None,
) -> Presentation:
    """Load a registered presentation file without interpreting its contents."""

    registered = _PRESENTATIONS.get(template_id)
    if registered is None:
        if path is None:
            raise PresentationContractError(f"未知报告展示模板: {template_id}")
        if version is None or not version.strip():
            raise PresentationContractError("本地报告展示模板必须显式提供版本")
        registered_path = None
        resolved_version = version.strip()
    else:
        relative_path, registered_version = registered
        registered_path = (_WORKSPACE_ROOT / relative_path).resolve()
        resolved_version = registered_version
    if path is None:
        assert registered_path is not None
        resolved_path = registered_path
    else:
        resolved_path = Path(path).resolve()
    try:
        source = resolved_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PresentationContractError(f"无法读取报告展示模板: {resolved_path}") from exc
    leaked_markers = [
        marker for marker in _FORBIDDEN_TEMPLATE_MARKERS if marker in source
    ]
    if leaked_markers:
        raise PresentationContractError(
            "报告展示模板包含内部文本: " + "、".join(leaked_markers)
        )
    if registered_path is None or resolved_path == registered_path:
        presentation_version = resolved_version
    elif version is not None and version.strip():
        presentation_version = version.strip()
    else:
        presentation_version = "custom"
    return Presentation(
        template_id=template_id,
        version=presentation_version,
        path=resolved_path,
        source=source,
        sha256=sha256(source.encode("utf-8")).hexdigest(),
        display_labels=(
            dict(display_labels)
            if display_labels is not None
            else _DISPLAY_LABELS.get(template_id, {})
        ),
    )


def render_presentation(presentation: Presentation, slots: Mapping[str, str]) -> str:
    """Fill every declared display slot and reject residual or unused values."""

    required = set(_SLOT_RE.findall(presentation.source))
    supplied = set(slots)
    missing = sorted(required - supplied)
    if missing:
        raise PresentationContractError("未提供展示槽位: " + "、".join(missing))
    unused = sorted(supplied - required)
    if unused:
        raise PresentationContractError("提供了模板未声明的展示槽位: " + "、".join(unused))
    rendered = _SLOT_RE.sub(lambda match: str(slots[match.group(1)]), presentation.source)
    return rendered.rstrip() + "\n"


def _file_provenance(path: Path) -> dict[str, str]:
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise PresentationContractError(f"无法读取报告契约文件: {path}") from exc
    return {"path": str(path.relative_to(_WORKSPACE_ROOT)), "sha256": sha256(content).hexdigest()}


def report_contract_provenance(
    template_id: str,
    *,
    input_contracts: Sequence[Mapping[str, str]],
    renderer: Mapping[str, str],
    prompt_id: str | None,
    criteria_path: str | Path | None = _RULES_PATH,
    template_path: str | Path | None = None,
    template_version: str | None = None,
    display_labels: Mapping[str, str | tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """Return JSON-safe provenance for a finished report bundle.

    A ``None`` criteria path is only for reports whose upstream deterministic
    engine owns its criteria.  Likewise, a ``None`` prompt ID records that no
    model prose stage participates in this report.
    """

    presentation = load_presentation(
        template_id,
        path=template_path,
        version=template_version,
        display_labels=display_labels,
    )
    template = {
        "id": presentation.template_id,
        "version": presentation.version,
        "sha256": presentation.sha256,
    }
    if criteria_path is None:
        criteria_registry: dict[str, str] = {"applicability": "not_applicable"}
    else:
        criteria_file = Path(criteria_path)
        criteria = _file_provenance(criteria_file)
        schema_match = _RULE_SCHEMA_RE.search(criteria_file.read_text(encoding="utf-8"))
        if schema_match is None:
            raise PresentationContractError(f"判据注册表缺少 schema_version: {criteria_file}")
        criteria_registry = {
            "id": criteria_file.stem,
            "revision": schema_match.group(1),
            "sha256": criteria["sha256"],
        }
    if prompt_id is None:
        prompt: dict[str, str] = {"applicability": "not_applicable"}
    else:
        try:
            prompt_relative, prompt_version = _PROMPTS[prompt_id]
        except KeyError as exc:
            raise PresentationContractError(f"未知报告生成约束: {prompt_id}") from exc
        prompt_file = _WORKSPACE_ROOT / prompt_relative
        prompt_provenance = _file_provenance(prompt_file)
        prompt = {
            "id": prompt_id,
            "version": prompt_version,
            "sha256": prompt_provenance["sha256"],
        }
    return {
        "template": template,
        "criteria_registry": criteria_registry,
        "input_contracts": [dict(item) for item in input_contracts],
        "renderer": dict(renderer),
        "prompt": prompt,
    }
