"""报告方法论之间共享的结构化数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class ReportRequest:
    """嬴政传入太乙的、已经完成意图识别的请求。"""

    method_id: str
    scope: Optional[str]
    period: str
    raw_path: str
    data_profile: str = "auto"


@dataclass(frozen=True)
class MethodDefinition:
    """一个可被嬴政定位的报告方法论。"""

    method_id: str
    report_name: str
    required_scope: str
    description: str
    available: bool
    analyzer: Optional[Callable[..., Any]] = None


@dataclass
class TelemetryMetric:
    """标准化后的单个遥测指标及其可选时间序列。"""

    name: str
    code: Optional[str]
    category: str
    value_counts: Dict[str, int] = field(default_factory=dict)
    samples: List[Dict[str, Any]] = field(default_factory=list)
    anomaly_events: List[Dict[str, Any]] = field(default_factory=list)
    source_path: str = ""
    min_value: Optional[float] = None
    max_value: Optional[float] = None


@dataclass
class NormalizedTelemetryData:
    """不同甘德输出外形归一化后的、方法论可消费的数据。"""

    profile: str
    scope: Optional[str]
    source_path: str
    data_range: Dict[str, Any]
    metrics: List[TelemetryMetric] = field(default_factory=list)
    anomalies: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MetricAssessment:
    """一个指标的可追溯判读结果。"""

    metric: TelemetryMetric
    status: str
    assessment_state: str
    sample_count: int
    normal_count: int
    abnormal_count: int
    normal_ratio: Optional[float]
    rule_source: Optional[str]
    unclassified_count: int = 0
    message: str = ""
    severity: Optional[str] = None


@dataclass
class ReportModel:
    """渲染器唯一允许读取的报告中间结果。"""

    request: ReportRequest
    title: str
    data_range: Dict[str, Any]
    source_path: str
    metrics: List[TelemetryMetric] = field(default_factory=list)
    assessments: List[MetricAssessment] = field(default_factory=list)
    charts: List[Dict[str, str]] = field(default_factory=list)
    anomalies: List[Dict[str, Any]] = field(default_factory=list)
    risk: Dict[str, Any] = field(default_factory=dict)
    score: Optional[float] = None
    coverage_ratio: float = 0.0
    confidence: str = "未评价"
    conclusions: List[str] = field(default_factory=list)
    quality_gate: Dict[str, Any] = field(default_factory=dict)
    evidence: Dict[str, Any] = field(default_factory=dict)
