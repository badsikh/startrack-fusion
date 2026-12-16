"""
甘德二代 · SQLite 缓存层

三层缓存架构：
  daily_snapshot — 每日快照（异常统计 + 统计详情）
  anomaly_detail — 异常明细（支持按时间/分系统钻取）
  
回退策略：缓存未命中 → 从原始 CSV 扫描 → 顺手写入缓存
"""

from .schema import get_db, init_db
from .writer import extract_and_save
from .reader import aggregate_snapshots, check_cache_coverage, usable_cache_dates

__all__ = [
    "get_db", "init_db",
    "extract_and_save",
    "aggregate_snapshots", "check_cache_coverage", "usable_cache_dates",
]
