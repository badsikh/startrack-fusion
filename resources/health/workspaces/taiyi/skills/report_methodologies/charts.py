"""分系统状态报告所需的、可复现的趋势与事件时间线图。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import ListedColormap

from .models import TelemetryMetric
from .subsystem_templates import (
    is_thermal_scope,
    thermal_template_parameters,
)


plt.rcParams["font.sans-serif"] = ["WenQuanYi Zen Hei", "Droid Sans Fallback"]
plt.rcParams["axes.unicode_minus"] = False


def _parse_time(value: Any) -> Optional[datetime]:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _safe_filename(value: str) -> str:
    return "".join(char if char.isalnum() else "_" for char in value)[:64] or "metric"


def _metric_points(metric: TelemetryMetric) -> List[tuple[datetime, float]]:
    points = []
    for sample in metric.samples:
        if not isinstance(sample, dict):
            continue
        timestamp = _parse_time(sample.get("time"))
        try:
            value = float(sample.get("value"))
        except (TypeError, ValueError):
            continue
        if timestamp is not None:
            points.append((timestamp, value))
    points.sort(key=lambda item: item[0])
    return points


def _render_trend(metric: TelemetryMetric, assets_dir: Path) -> Optional[Dict[str, str]]:
    points = _metric_points(metric)
    if not points:
        return None
    filename = f"trend_{_safe_filename(metric.code or metric.name)}.png"
    figure, axis = plt.subplots(figsize=(8, 3.5))
    axis.plot([item[0] for item in points], [item[1] for item in points], marker="o")
    axis.set_title(f"{metric.name} ({metric.code or '无代号'}) 状态变化趋势")
    axis.set_xlabel("时间")
    axis.set_ylabel("遥测值")
    axis.grid(alpha=0.3)
    figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(assets_dir / filename, dpi=144)
    plt.close(figure)
    return {
        "kind": "trend",
        "filename": filename,
        "relative_path": f"assets/{filename}",
        "caption": f"{metric.name} 状态变化趋势",
    }


def _render_thermal_group(
    metrics: Iterable[TelemetryMetric],
    *,
    caption: str,
    filename: str,
    group: str,
    assets_dir: Path,
) -> Optional[Dict[str, str]]:
    """在同一图内展示一组热控测点的真实时间序列。"""

    series = [(metric, _metric_points(metric)) for metric in metrics]
    series = [(metric, points) for metric, points in series if points]
    if not series:
        return None

    figure, axis = plt.subplots(figsize=(10, 4.5))
    for metric, points in series:
        axis.plot(
            [item[0] for item in points],
            [item[1] for item in points],
            marker="o",
            label=f"{metric.name} ({metric.code})",
        )
    axis.set_title(caption)
    axis.set_xlabel("时间")
    axis.set_ylabel("温度（℃）")
    axis.grid(alpha=0.3)
    axis.legend(loc="best", fontsize=8)
    figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(assets_dir / filename, dpi=144)
    plt.close(figure)
    return {
        "kind": "trend",
        "filename": filename,
        "relative_path": f"assets/{filename}",
        "caption": caption,
        "group": group,
    }


def _render_event_timeline(anomalies: Iterable[Dict[str, Any]], assets_dir: Path) -> Optional[Dict[str, str]]:
    points = []
    for event in anomalies:
        for timestamp in event.get("timestamps", []):
            parsed = _parse_time(timestamp)
            if parsed is not None:
                points.append((parsed, event.get("name", "未知指标")))
    if not points:
        return None
    points.sort(key=lambda item: item[0])
    labels = list(dict.fromkeys(label for _, label in points))
    positions = {label: index for index, label in enumerate(labels)}
    filename = "anomaly_event_timeline.png"
    figure, axis = plt.subplots(figsize=(8, max(2.5, len(labels) * 0.8)))
    axis.scatter(
        [timestamp for timestamp, _ in points],
        [positions[label] for _, label in points],
        color="#c0392b",
    )
    axis.set_title("异常事件时间线")
    axis.set_xlabel("时间")
    axis.set_yticks(list(positions.values()), labels)
    axis.grid(axis="x", alpha=0.3)
    figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(assets_dir / filename, dpi=144)
    plt.close(figure)
    return {
        "kind": "event_timeline",
        "filename": filename,
        "relative_path": f"assets/{filename}",
        "caption": "异常事件时间线（原始时间戳）",
    }


def generate_measurement_charts(
    counter_trend: Dict[str, Any],
    _anomalies: Iterable[Dict[str, Any]],
    assets_dir: str | Path,
) -> List[Dict[str, str]]:
    """Render one A/B CAN request-counter trend backed by raw ClickHouse samples."""

    output = Path(assets_dir)
    output.mkdir(parents=True, exist_ok=True)
    series = counter_trend.get("series") if isinstance(counter_trend, dict) else None
    if not isinstance(series, dict):
        return []
    plotted: list[tuple[str, list[tuple[datetime, float]]]] = []
    for code in ("TMC001", "TMC031"):
        points = []
        for sample in series.get(code, []):
            if not isinstance(sample, dict):
                continue
            timestamp = _parse_time(sample.get("time"))
            try:
                value = float(sample.get("value"))
            except (TypeError, ValueError):
                continue
            if timestamp is not None:
                points.append((timestamp, value))
        if len(points) < 2:
            return []
        plotted.append((code, sorted(points, key=lambda item: item[0])))
    figure, axis = plt.subplots(figsize=(10, 4.5))
    labels = {"TMC001": "测控A机CAN遥测请求计数（TMC001）", "TMC031": "测控B机CAN遥测请求计数（TMC031）"}
    colors = {"TMC001": "#2e86ab", "TMC031": "#d35400"}
    for code, points in plotted:
        axis.plot([timestamp for timestamp, _ in points], [value for _, value in points], marker="o", label=labels[code], color=colors[code])
    for event in counter_trend.get("joint_stagnation_events", []):
        if not isinstance(event, dict):
            continue
        start = _parse_time(event.get("start_time"))
        end = _parse_time(event.get("end_time"))
        if start is not None and end is not None:
            axis.axvspan(start, end, color="#c0392b", alpha=0.18)
    caption = "测控A/B机CAN遥测请求计数趋势"
    filename = "measurement_counter_trend.png"
    axis.set_title(caption)
    axis.set_xlabel("时间")
    axis.set_ylabel("CAN遥测请求计数")
    axis.grid(alpha=0.3)
    axis.legend(loc="best", fontsize=8)
    figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(output / filename, dpi=144)
    plt.close(figure)
    return [{"kind": "measurement_counter_trend", "filename": filename, "relative_path": f"assets/{filename}", "caption": caption}]


def generate_charts(
    metrics: Iterable[TelemetryMetric],
    anomalies: Iterable[Dict[str, Any]],
    assets_dir: str | Path,
    *,
    scope: str | None = None,
) -> List[Dict[str, str]]:
    """优先绘制真实序列趋势；无序列时仅绘制原始异常事件时间线。"""

    output = Path(assets_dir)
    output.mkdir(parents=True, exist_ok=True)
    metrics = list(metrics)

    if is_thermal_scope(scope):
        by_code = {metric.code: metric for metric in metrics if metric.code}
        grouped_charts = []
        groups = (
            ("核心温度", "核心温度状态变化趋势", "thermal_core_temperature_trend.png"),
            ("部件温度", "关键部件温度状态变化趋势", "thermal_component_temperature_trend.png"),
        )
        for category, caption, filename in groups:
            grouped_metrics = [
                by_code[parameter.code]
                for parameter in thermal_template_parameters()
                if parameter.category == category and parameter.code in by_code
            ]
            chart = _render_thermal_group(
                grouped_metrics,
                caption=caption,
                filename=filename,
                group=category,
                assets_dir=output,
            )
            if chart:
                grouped_charts.append(chart)
        if grouped_charts:
            return grouped_charts

    charts: List[Dict[str, str]] = []
    for metric in metrics:
        chart = _render_trend(metric, output)
        if chart:
            charts.append(chart)
    if not charts:
        chart = _render_event_timeline(anomalies, output)
        if chart:
            charts.append(chart)
    return charts


def _route_items(route_telemetry: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    items = route_telemetry.get("items")
    if not isinstance(items, list):
        return {}
    return {
        str(item["code"]): item
        for item in items
        if isinstance(item, Mapping) and isinstance(item.get("code"), str)
    }


def _route_resource_chart(
    item: Mapping[str, Any] | None,
    *,
    code: str,
    name: str,
    kind: str,
    filename: str,
    assets_dir: Path,
) -> Dict[str, str]:
    points: list[tuple[datetime, float]] = []
    if isinstance(item, Mapping) and isinstance(item.get("series"), list):
        for sample in item["series"]:
            if not isinstance(sample, Mapping):
                continue
            timestamp = _parse_time(sample.get("time"))
            try:
                value = float(sample.get("value"))
            except (TypeError, ValueError):
                continue
            if timestamp is not None:
                points.append((timestamp, value))
    points.sort(key=lambda point: point[0])
    figure, axis = plt.subplots(figsize=(8, 3.5))
    if len(points) >= 2:
        axis.plot([point[0] for point in points], [point[1] for point in points], marker="o", color="#2878b5")
    else:
        axis.text(0.5, 0.5, "无连续有效观测", ha="center", va="center", transform=axis.transAxes)
    for threshold, color in ((30, "#2e8b57"), (50, "#d98c10"), (80, "#c0392b")):
        axis.axhline(threshold, color=color, linestyle="--", linewidth=1, alpha=0.8)
    axis.set_title(f"{name}（{code}）趋势")
    axis.set_xlabel("UTC 时间")
    axis.set_ylabel("占用率（%）")
    axis.set_ylim(0, 100)
    axis.grid(alpha=0.3)
    if points:
        figure.autofmt_xdate()
    figure.tight_layout()
    figure.savefig(assets_dir / filename, dpi=144)
    plt.close(figure)
    return {
        "kind": kind,
        "filename": filename,
        "relative_path": f"assets/{filename}",
        "caption": f"{name}趋势（仅真实观测；30/50/80% 为分箱参考线）",
    }


def _route_state_matrix_chart(
    route_telemetry: Mapping[str, Any],
    items: Mapping[str, Mapping[str, Any]],
    assets_dir: Path,
) -> Dict[str, str]:
    matrix = route_telemetry.get("matrix")
    matrix = matrix if isinstance(matrix, Mapping) else {}
    columns = matrix.get("columns") if isinstance(matrix.get("columns"), list) else []
    rows = matrix.get("rows") if isinstance(matrix.get("rows"), Mapping) else {}
    codes = list(rows)
    plot_data = []
    labels = []
    for code in codes:
        cells = rows.get(code) if isinstance(rows.get(code), Mapping) else {}
        plot_data.append([0 if cells.get(column) == "normal" else 1 if cells.get(column) == "abnormal" else 2 for column in columns])
        item = items.get(code, {})
        labels.append(f"{code} {item.get('name', '')}".strip())
    figure, axis = plt.subplots(figsize=(max(8, len(columns) * 0.85), max(5, len(codes) * 0.38)))
    if plot_data and columns:
        axis.imshow(plot_data, aspect="auto", interpolation="nearest", cmap=ListedColormap(["#4daf4a", "#d73027", "#bdbdbd"]), vmin=0, vmax=2)
        axis.set_xticks(range(len(columns)), columns, rotation=45, ha="right", fontsize=8)
        axis.set_yticks(range(len(codes)), labels, fontsize=7)
    else:
        axis.text(0.5, 0.5, "无可绘制状态矩阵", ha="center", va="center", transform=axis.transAxes)
    axis.set_title("路由运行与端口状态矩阵（绿：正常；红：异常；灰：缺失）")
    axis.set_xlabel("UTC 时段")
    axis.set_ylabel("路由状态项")
    figure.tight_layout()
    filename = "route_state_matrix.png"
    figure.savefig(assets_dir / filename, dpi=144)
    plt.close(figure)
    return {
        "kind": "route_state_matrix",
        "filename": filename,
        "relative_path": f"assets/{filename}",
        "caption": "路由运行与端口状态矩阵（缺失单元格不推定为正常）",
    }


def generate_route_charts(
    route_telemetry: Mapping[str, Any], assets_dir: str | Path
) -> List[Dict[str, str]]:
    """Generate the fixed four router charts from a route_key_telemetry_v1 payload."""

    output = Path(assets_dir)
    output.mkdir(parents=True, exist_ok=True)
    items = _route_items(route_telemetry)
    charts = [
        _route_resource_chart(items.get("TML006"), code="TML006", name="CPU占用率", kind="route_cpu_trend", filename="route_cpu_trend.png", assets_dir=output),
        _route_resource_chart(items.get("TML007"), code="TML007", name="内存占用率", kind="route_memory_trend", filename="route_memory_trend.png", assets_dir=output),
        _route_resource_chart(items.get("TML008"), code="TML008", name="磁盘占用率", kind="route_disk_trend", filename="route_disk_trend.png", assets_dir=output),
        _route_state_matrix_chart(route_telemetry, items, output),
    ]
    return charts
