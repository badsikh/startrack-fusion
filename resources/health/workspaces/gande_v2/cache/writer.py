"""
Writer: extract structured data from gande raw_result → SQLite.

Handles all 9 diagnostic tasks by extracting common fields:
  - 异常统计 (anomaly summary per subsystem)
  - 异常详情 (individual anomaly records)
  - 统计详情 (data statistics)

Flexible extraction: tasks without these exact field names still work;
missing fields are stored as empty.
"""

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from .schema import get_db, init_db


def _json_default(value: Any) -> Any:
    """Convert telemetry scalar types such as pandas Timestamp for JSON."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return isoformat()

    item = getattr(value, "item", None)
    if callable(item):
        return item()

    return str(value)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=_json_default)


def _positive_data_points(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _has_data_time(inner: dict) -> bool:
    data_time = inner.get("数据时间")
    if data_time is None:
        key_parameters = inner.get("key_parameters")
        if isinstance(key_parameters, dict):
            data_time = key_parameters.get("数据时间")

    if isinstance(data_time, dict):
        start = data_time.get("开始时间", data_time.get("start_time"))
        end = data_time.get("结束时间", data_time.get("end_time", start))
        return bool(start and end)
    return bool(data_time)


def is_usable_q01_result(raw_result: dict) -> bool:
    """Whether a Q01 result is safe to persist as a daily cache snapshot."""
    inner = raw_result.get("raw_result", raw_result)
    if not isinstance(inner, dict):
        return False

    key_parameters = inner.get("key_parameters")
    if isinstance(key_parameters, dict):
        data_points = key_parameters.get("数据长度", inner.get("数据长度", 0))
    else:
        data_points = inner.get("数据长度", 0)

    return _positive_data_points(data_points) and _has_data_time(inner)


def extract_date(raw_result: dict) -> Optional[str]:
    """
    Extract YYYY-MM-DD from raw_result meta.input_time.
    
    Priority: start_time > target_time > meta.timestamp > today.
    """
    meta = raw_result.get("meta", {})
    input_time = meta.get("input_time", {})

    for key in ("start_time", "target_time", "end_time"):
        val = input_time.get(key)
        if val and isinstance(val, str) and len(val) >= 10:
            return val[:10]

    ts = meta.get("timestamp", "")
    if len(ts) >= 8:
        return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"

    return datetime.now().strftime("%Y-%m-%d")


def extract_anomaly_summary(inner: dict) -> dict:
    """Extract anomaly summary. Tries common key names."""
    # Direct match
    if "异常统计" in inner:
        return inner["异常统计"]
    # Task-specific fallbacks
    for key in ("异常统计", "anomaly_summary", "summary", "统计"):
        if key in inner and isinstance(inner[key], dict):
            return inner[key]
    key_parameters = inner.get("key_parameters")
    if isinstance(key_parameters, dict) and isinstance(key_parameters.get("异常统计"), dict):
        return key_parameters["异常统计"]
    return {}


def extract_anomaly_details(inner: dict) -> List[dict]:
    """Extract anomaly detail records. Returns list of dicts.

    Supports two formats:
      1. List (new SKILL.md format):
         [{"时间":..., "分系统":..., "异常类型":..., "值":..., "阈值":...}, ...]
      2. Dict (legacy Q01 output):
         {子系统: {异常类型: {数量: N, 时间戳: [ts1, ts2, ...]}}}
         Expanded to per-timestamp records.
    """
    ad = inner.get("异常详情")
    if ad is None:
        full_data = inner.get("full_data")
        if isinstance(full_data, dict):
            ad = full_data.get("异常详情")
    if ad is None:
        return []

    # Format 1: list → return as-is
    if isinstance(ad, list):
        return ad

    # Format 2: dict → expand {subsystem: {atype: {数量, 时间戳}}}
    if isinstance(ad, dict):
        records = []
        for subsystem, anomalies in ad.items():
            if not isinstance(anomalies, dict):
                continue
            for atype, detail in anomalies.items():
                if not isinstance(detail, dict):
                    continue
                timestamps = detail.get("时间戳", [])
                if timestamps:
                    for ts in timestamps:
                        records.append({
                            "时间": ts,
                            "分系统": subsystem,
                            "异常类型": atype,
                        })
                else:
                    records.append({
                        "时间": "",
                        "分系统": subsystem,
                        "异常类型": atype,
                    })
        return records

    return []


def extract_stats_detail(inner: dict) -> dict:
    """Extract statistics detail."""
    if "统计详情" in inner:
        return inner["统计详情"]
    for key in ("统计详情", "stats", "statistics", "统计信息"):
        if key in inner and isinstance(inner[key], dict):
            return inner[key]
    full_data = inner.get("full_data")
    if isinstance(full_data, dict) and isinstance(full_data.get("统计详情"), dict):
        return full_data["统计详情"]
    return {}


def save_snapshot(
    task_id: str,
    satellite: str,
    date: str,
    anomaly_summary: dict,
    stats_detail: dict,
    raw_result: dict,
) -> int:
    """Insert a daily_snapshot row. Returns snapshot_id. Uses INSERT OR REPLACE."""
    db = get_db()

    db.execute(
        """INSERT OR REPLACE INTO daily_snapshot 
           (task_id, satellite, date, anomaly_summary, stats_detail, raw_result_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            task_id,
            satellite,
            date,
            _json_dumps(anomaly_summary),
            _json_dumps(stats_detail),
            _json_dumps(raw_result),
        ),
    )
    db.commit()

    snapshot_id = db.execute("SELECT last_insert_rowid()").fetchone()[0]
    db.close()
    return snapshot_id


def save_anomaly_details(snapshot_id: int, details: List[dict]):
    """Insert anomaly_detail rows for a snapshot."""
    if not details:
        return

    db = get_db()
    rows = []
    for d in details:
        rows.append((
            snapshot_id,
            _json_default(d.get("时间", d.get("timestamp", ""))),
            d.get("分系统", d.get("subsystem", "")),
            d.get("异常类型", d.get("anomaly_type", d.get("type", ""))),
            _json_default(d.get("值", d.get("value"))),
            _json_default(d.get("阈值", d.get("threshold"))),
            _json_dumps(
                {k: v for k, v in d.items()
                 if k not in ("时间", "timestamp", "分系统", "subsystem",
                              "异常类型", "anomaly_type", "type",
                              "值", "value", "阈值", "threshold")},
            ) if any(k not in ("时间", "timestamp", "分系统", "subsystem",
                               "异常类型", "anomaly_type", "type",
                               "值", "value", "阈值", "threshold")
                     for k in d) else None
        ))

    db.executemany(
        """INSERT INTO anomaly_detail 
           (snapshot_id, timestamp, subsystem, anomaly_type, value, threshold, extra_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    db.commit()
    db.close()


def extract_and_save(raw_result: dict) -> Optional[int]:
    """
    Extract structured data from a gande raw_result and save to SQLite.
    
    Args:
        raw_result: full gande output dict with meta + raw_result keys
    
    Returns:
        snapshot_id if successful, None if date cannot be determined
    
    Raises:
        ValueError: if date extraction fails
    """
    init_db()

    meta = raw_result.get("meta", {})
    task_id = meta.get("task_id", "Q01")
    satellite = meta.get("satellite", "SCS-01-01")
    date = extract_date(raw_result)

    inner = raw_result.get("raw_result", raw_result)

    # Q01 is the only daily-cache task. Empty or un-timestamped Q01 output
    # must remain a cache miss instead of poisoning future range requests.
    if task_id == "Q01" and not is_usable_q01_result(raw_result):
        return None

    anomaly_summary = extract_anomaly_summary(inner)
    anomaly_details = extract_anomaly_details(inner)
    stats_detail = extract_stats_detail(inner)

    # Ensure stats_detail has basic fields
    if "日期" not in stats_detail:
        stats_detail["日期"] = date
    if "总数据点数" not in stats_detail:
        key_parameters = inner.get("key_parameters")
        if isinstance(key_parameters, dict):
            stats_detail["总数据点数"] = key_parameters.get("数据长度", 0)
        else:
            stats_detail["总数据点数"] = inner.get("数据长度", 0)

    snapshot_id = save_snapshot(
        task_id, satellite, date,
        anomaly_summary, stats_detail, raw_result,
    )
    save_anomaly_details(snapshot_id, anomaly_details)

    return snapshot_id


def batch_save(raw_results: List[dict]) -> List[int]:
    """Save multiple raw_results. Returns list of snapshot_ids."""
    return [extract_and_save(r) for r in raw_results if r]
