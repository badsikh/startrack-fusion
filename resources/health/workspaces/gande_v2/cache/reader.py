"""
Reader: query SQLite cache and aggregate into virtual raw_result.

When cache is fully hit for a date range, the aggregated result is
structurally equivalent to a gande real-time scan output, and can be
fed directly to taiyi's interpretation engine.
"""

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .schema import get_db


# ═══════════════════════════════════════════════════════════════
# 诊断路由表（与 pipeline.py 对齐）
# ═══════════════════════════════════════════════════════════════

TASK_LABELS: Dict[str, str] = {
    "Q01": "遥测数据统计概览",
    "Q11": "蓄电池工况与寿命遥测数据统计概览",
    "Q12": "太阳翼输出衰降遥测数据统计概览",
    "Q13": "传感器异常遥测数据统计概览",
    "Q15": "卫星能源危机遥测数据统计概览",
    "Q16": "安全模式故障遥测数据统计概览",
    "Q17": "应答机异常遥测数据统计概览",
    "Q18": "在轨能源平衡预测遥测数据统计概览",
    "Q19": "蓄电池平衡分析遥测数据统计概览",
}

TASK_NAMES: Dict[str, str] = {
    "Q01": "系统状态信息获取",
    "Q11": "蓄电池工况与寿命评估",
    "Q12": "太阳翼输出衰降评估",
    "Q13": "传感器异常检测",
    "Q15": "卫星能源危机评估",
    "Q16": "安全模式故障检测",
    "Q17": "应答机异常检测",
    "Q18": "在轨能源平衡预测",
    "Q19": "蓄电池平衡分析",
}


def _positive_data_points(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        return float(value) > 0
    except (TypeError, ValueError):
        return False


def _has_data_time(raw_result: Any) -> bool:
    if not isinstance(raw_result, dict):
        return False

    inner = raw_result.get("raw_result", raw_result)
    if not isinstance(inner, dict):
        return False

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


def is_usable_snapshot(row: Any) -> bool:
    """Reject legacy cache rows that contain no actual telemetry payload."""
    try:
        stats_detail = json.loads(row["stats_detail"])
        raw_result = json.loads(row["raw_result_json"])
    except (KeyError, TypeError, json.JSONDecodeError):
        return False

    return (
        isinstance(stats_detail, dict)
        and _positive_data_points(stats_detail.get("总数据点数"))
        and _has_data_time(raw_result)
    )


def usable_cache_dates(
    task_id: str,
    satellite: str,
    start_date: str,
    end_date: str,
) -> List[str]:
    """Return only dates backed by a usable daily snapshot."""
    db = get_db(readonly=True)
    try:
        rows = db.execute(
            """SELECT date, stats_detail, raw_result_json FROM daily_snapshot
               WHERE task_id=? AND satellite=? AND date BETWEEN ? AND ?""",
            (task_id, satellite, start_date, end_date),
        ).fetchall()
    finally:
        db.close()
    return [row["date"] for row in rows if is_usable_snapshot(row)]


def _fmt_detail(row) -> dict:
    """Convert an anomaly_detail DB row to the standard dict format."""
    d = {
        "时间": row["timestamp"],
        "分系统": row["subsystem"],
        "异常类型": row["anomaly_type"],
        "值": row["value"],
        "阈值": row["threshold"],
    }
    # Merge extra fields
    if row["extra_json"]:
        try:
            extra = json.loads(row["extra_json"])
            d.update(extra)
        except json.JSONDecodeError:
            pass
    return d


def aggregate_snapshots(
    task_id: str,
    satellite: str,
    start_date: str,
    end_date: str,
) -> Optional[dict]:
    """
    Aggregate daily snapshots for a date range into a virtual raw_result.

    Args:
        task_id: e.g. "Q01"
        satellite: e.g. "SCS-01-01"
        start_date: "YYYY-MM-DD"
        end_date: "YYYY-MM-DD"

    Returns:
        Full raw_result dict (meta + raw_result), or None if no cache hits.
    """
    db = get_db(readonly=True)

    rows = db.execute(
        """SELECT * FROM daily_snapshot 
           WHERE task_id=? AND satellite=? AND date BETWEEN ? AND ?
           ORDER BY date""",
        (task_id, satellite, start_date, end_date),
    ).fetchall()

    rows = [row for row in rows if is_usable_snapshot(row)]
    if not rows:
        db.close()
        return None

    # ── Aggregate ──────────────────────────────────────────
    merged_summary: Dict[str, Dict] = {}
    all_details: List[dict] = []
    total_data_points = 0
    cache_dates: List[str] = []

    for row in rows:
        cache_dates.append(row["date"])

        # Merge anomaly_summary
        try:
            anomaly_summary = json.loads(row["anomaly_summary"])
        except (json.JSONDecodeError, TypeError):
            anomaly_summary = {}

        for subsystem, info in anomaly_summary.items():
            if subsystem not in merged_summary:
                merged_summary[subsystem] = {"异常次数": 0}
            if isinstance(info, dict):
                merged_summary[subsystem]["异常次数"] += info.get("异常次数", 0)
            elif isinstance(info, (int, float)):
                merged_summary[subsystem]["异常次数"] += int(info)

        # Collect stats
        try:
            stats_detail = json.loads(row["stats_detail"])
        except (json.JSONDecodeError, TypeError):
            stats_detail = {}
        total_data_points += stats_detail.get("总数据点数", 0)

        # Collect anomaly details
        details = db.execute(
            "SELECT * FROM anomaly_detail WHERE snapshot_id=? ORDER BY timestamp",
            (row["id"],),
        ).fetchall()
        all_details.extend(details)

    db.close()

    # Re-compute status based on cumulative anomaly count
    for sub in merged_summary:
        count = merged_summary[sub]["异常次数"]
        if count == 0:
            merged_summary[sub]["状态"] = "正常"
        elif count < 10:
            merged_summary[sub]["状态"] = "关注"
        else:
            merged_summary[sub]["状态"] = "需排查"

    # ── Build virtual raw_result ───────────────────────────
    d1 = datetime.strptime(start_date, "%Y-%m-%d")
    d2 = datetime.strptime(end_date, "%Y-%m-%d")
    expected_days = (d2 - d1).days + 1
    hit_days = len(rows)

    return {
        "meta": {
            "task_id": task_id,
            "output_label": TASK_LABELS.get(task_id, "遥测数据统计概览"),
            "user_query": f"缓存查询: {TASK_NAMES.get(task_id, task_id)}",
            "input_time": {
                "start_time": f"{start_date}T00:00:00",
                "end_time": f"{end_date}T23:59:59",
            },
            "satellite": satellite,
            "source": "cache",
            "timestamp": datetime.now().strftime("%Y%m%d_%H%M%S"),
            "cache_info": {
                "hit_days": hit_days,
                "expected_days": expected_days,
                "hit_rate": round(hit_days / max(expected_days, 1), 2),
                "cache_dates": cache_dates,
            },
        },
        "raw_result": {
            "异常统计": merged_summary,
            "异常详情": [_fmt_detail(d) for d in all_details],
            "统计详情": {
                "总数据点数": total_data_points,
                "覆盖时间范围": f"{start_date} 至 {end_date}",
                "缓存命中天数": hit_days,
                "缓存期望天数": expected_days,
            },
            "时间": {
                "开始时间": f"{start_date}T00:00:00",
                "结束时间": f"{end_date}T23:59:59",
            },
            "数据长度": total_data_points,
        },
    }


def check_cache_coverage(
    task_id: str,
    satellite: str,
    start_date: str,
    end_date: str,
) -> dict:
    """
    Check cache coverage without doing full aggregation.
    
    Returns:
        dict with hit_days, expected_days, hit_rate,
        fully_cached, partially_cached, miss (booleans)
    """
    db = get_db(readonly=True)

    d1 = datetime.strptime(start_date, "%Y-%m-%d")
    d2 = datetime.strptime(end_date, "%Y-%m-%d")
    expected_days = (d2 - d1).days + 1

    try:
        rows = db.execute(
            """SELECT date, stats_detail, raw_result_json FROM daily_snapshot
               WHERE task_id=? AND satellite=? AND date BETWEEN ? AND ?""",
            (task_id, satellite, start_date, end_date),
        ).fetchall()
    finally:
        db.close()

    usable_dates = [row["date"] for row in rows if is_usable_snapshot(row)]
    invalid_dates = [row["date"] for row in rows if not is_usable_snapshot(row)]
    hit = len(usable_dates)

    hit_rate = hit / max(expected_days, 1)

    return {
        "hit_days": hit,
        "expected_days": expected_days,
        "hit_rate": round(hit_rate, 2),
        "fully_cached": hit_rate >= 0.95,
        "partially_cached": hit_rate >= 0.80,
        "miss": hit_rate < 0.80,
        "cache_dates": usable_dates,
        "invalid_dates": invalid_dates,
    }
