"""A/B CAN telemetry-request counter trend data for measurement reports."""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .thermal_key_telemetry import (
    DEFAULT_CONFIG,
    DEFAULT_TABLE,
    _identifier,
    _load_connection,
    _query_runner,
    _sql_literal,
    _time_sql,
)


MEASUREMENT_COUNTER_TREND_SCHEMA = "measurement_counter_trend_v1"
COUNTER_CODES = ("TMC001", "TMC031")
STAGNATION_THRESHOLD_SECONDS = 10.0
MAX_SAMPLE_GAP_SECONDS = 3.0


class MeasurementCounterTrendError(RuntimeError):
    """Raised when measurement counter trend data cannot be produced safely."""


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _counter_value(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def build_measurement_counter_series_query(
    *, table: str, satellite: str, start: str | datetime, end: str | datetime
) -> str:
    """Build the bounded numeric series query for A/B CAN request counters."""

    codes = ", ".join(_sql_literal(code) for code in COUNTER_CODES)
    return f"""
WITH toFloat64OrNull(toString(value)) AS counter_value
SELECT
  onboard_time_utc AS timestamp,
  param_code AS code,
  counter_value
FROM {_identifier(table, 'ClickHouse 数据表名')}
WHERE id = {_sql_literal(satellite)}
  AND param_code IN ({codes})
  AND onboard_time_utc >= {_time_sql(start)}
  AND onboard_time_utc <= {_time_sql(end)}
  AND counter_value IS NOT NULL
ORDER BY param_code, onboard_time_utc
""".strip()


def normalize_counter_samples(rows: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, object]]]:
    """Keep sorted, finite counter samples for exactly the two selected counters."""

    samples: dict[str, list[tuple[datetime, float]]] = {code: [] for code in COUNTER_CODES}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = row.get("code")
        if code not in samples:
            continue
        timestamp = _parse_time(row.get("timestamp"))
        value = _counter_value(row.get("counter_value"))
        if timestamp is None or value is None:
            continue
        samples[str(code)].append((timestamp, value))
    return {
        code: [{"time": timestamp.isoformat(), "value": value} for timestamp, value in sorted(values)]
        for code, values in samples.items()
    }


def _stagnation_segments(
    samples: Iterable[dict[str, object]], *, max_gap_seconds: float
) -> list[tuple[datetime, datetime]]:
    points = []
    for sample in samples:
        if not isinstance(sample, dict):
            continue
        timestamp = _parse_time(sample.get("time"))
        value = _counter_value(sample.get("value"))
        if timestamp is not None and value is not None:
            points.append((timestamp, value))
    points.sort(key=lambda item: item[0])
    segments: list[tuple[datetime, datetime]] = []
    start: datetime | None = None
    end: datetime | None = None
    for previous, current in zip(points, points[1:]):
        previous_time, previous_value = previous
        current_time, current_value = current
        elapsed = (current_time - previous_time).total_seconds()
        if elapsed <= 0 or elapsed > max_gap_seconds:
            if start is not None and end is not None:
                segments.append((start, end))
            start = end = None
        elif current_value == previous_value:
            start = previous_time if start is None else start
            end = current_time
        else:
            if start is not None and end is not None:
                segments.append((start, end))
            start = end = None
    if start is not None and end is not None:
        segments.append((start, end))
    return segments


def _merge_intervals(intervals: Iterable[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals, key=lambda item: item[0]):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def detect_joint_counter_stagnation(
    samples_by_code: dict[str, list[dict[str, object]]],
    *,
    threshold_seconds: float = STAGNATION_THRESHOLD_SECONDS,
    max_gap_seconds: float = MAX_SAMPLE_GAP_SECONDS,
) -> list[dict[str, object]]:
    """Find continuous A/B flat-counter overlaps that meet the fault threshold."""

    if threshold_seconds <= 0 or max_gap_seconds <= 0:
        raise MeasurementCounterTrendError("共同停滞判定阈值必须为正数")
    a_segments = _stagnation_segments(samples_by_code.get("TMC001", []), max_gap_seconds=max_gap_seconds)
    b_segments = _stagnation_segments(samples_by_code.get("TMC031", []), max_gap_seconds=max_gap_seconds)
    overlaps = _merge_intervals(
        (max(a_start, b_start), min(a_end, b_end))
        for a_start, a_end in a_segments
        for b_start, b_end in b_segments
        if max(a_start, b_start) <= min(a_end, b_end)
    )
    events = []
    for start, end in overlaps:
        duration_seconds = (end - start).total_seconds()
        if duration_seconds >= threshold_seconds:
            events.append(
                {
                    "name": "测控A/B机CAN遥测请求计数同时停滞",
                    "code": "TMC001／TMC031",
                    "type": "共同停滞≥10秒",
                    "count": 1,
                    "timestamps": [start.isoformat(), end.isoformat()],
                    "start_time": start.isoformat(),
                    "end_time": end.isoformat(),
                    "duration_seconds": duration_seconds,
                    "source_path": "clickhouse:measurement_counter_trend",
                }
            )
    return events


def query_measurement_counter_trend(
    *, output_path: str | Path, satellite: str, start: str | datetime, end: str | datetime,
    config_path: str | Path = DEFAULT_CONFIG,
) -> dict[str, object]:
    """Query and persist the report-only A/B CAN counter trend input."""

    connection, table = _load_connection(config_path)
    client = None
    try:
        client, query_runner = _query_runner(connection)
        samples = normalize_counter_samples(query_runner(build_measurement_counter_series_query(
            table=table or DEFAULT_TABLE, satellite=satellite, start=start, end=end,
        )))
    finally:
        if client is not None:
            client.close()
    payload: dict[str, object] = {
        "schema_version": MEASUREMENT_COUNTER_TREND_SCHEMA,
        "source": {"kind": "clickhouse", "database": str(connection["database"]), "table": table or DEFAULT_TABLE},
        "request": {"satellite": satellite, "requested_time_range": {"start_time": str(start), "end_time": str(end)}},
        "series": samples,
        "joint_stagnation_events": detect_joint_counter_stagnation(samples),
    }
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload
