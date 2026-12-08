"""
sat-skills 公共工具：数据目录、凭据加载与产物自动清理。

数据根目录解析顺序：
  1. 环境变量 SAT_DATA_DIR
  2. <工作区根目录>/sat_data （由脚本位置自动推导，可随仓库移动）

目录布局：
  sat_data/
  ├── tle/               TLE 按日缓存（持久保留，可做历史轨道分析）
  ├── tmp/               中间产物（fetch/orbit 输出），超 TTL 自动清理
  ├── results/           规划结果（plan 输出），独立 TTL
  └── credentials.json   API 凭据（不入库，见 load_credential）

环境变量：
  SAT_DATA_DIR             覆盖数据根目录
  SAT_TMP_TTL_DAYS         tmp 保留天数，默认 7
  SAT_RESULTS_TTL_DAYS     results 保留天数，默认 30，0 表示永久保留
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# _common.py 位于 <workspace>/skills/<skill>/scripts/ 下，向上三级即工作区根目录
WORKSPACE_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = Path(os.environ.get("SAT_DATA_DIR", str(WORKSPACE_ROOT / "sat_data")))

TLE_DIR = DATA_ROOT / "tle"
TMP_DIR = DATA_ROOT / "tmp"
RESULTS_DIR = DATA_ROOT / "results"
CREDENTIALS_FILE = DATA_ROOT / "credentials.json"

TMP_TTL_DAYS = float(os.environ.get("SAT_TMP_TTL_DAYS", "7"))
RESULTS_TTL_DAYS = float(os.environ.get("SAT_RESULTS_TTL_DAYS", "30"))

CST = timezone(timedelta(hours=8), name="CST")
UTC = timezone.utc

TIME_FMT = "%Y-%m-%d %H:%M:%S"

# ── 卫星注册表 ─────────────────────────────────────────────────────
# SCS-01 星座 12 颗：NORAD ID 63982~63993
# SCS-01-01 / SCS-01-02 是计算星，无成像载荷；成像任务默认用 SCS-01-03
SATELLITES = {
    "SCS-01-01": "63984",
    "SCS-01-02": "63982", 
    "SCS-01-03": "63986",
    "SCS-01-04": "63988",
    "SCS-01-05": "63992",
    "SCS-01-06": "63991",
    "SCS-01-07": "63983", 
    "SCS-01-08": "63987",
    "SCS-01-09": "63990",
    "SCS-01-10": "63993",
    "SCS-01-11": "63989",
    "SCS-01-12": "63985"
}
COMPUTE_ONLY = {"SCS-01-01", "SCS-01-02"}
DEFAULT_SAT_NAME = "SCS-01-03"
DEFAULT_SAT_ID = SATELLITES[DEFAULT_SAT_NAME]


def resolve_sat_id(value: Optional[str]) -> str:
    """接受卫星名（SCS-01-03）或 NORAD ID（数字字符串），统一返回 NORAD ID。
    None/空 → 默认成像星。未知输入按原值返回，让上层 API 自己报错。"""
    if not value:
        return DEFAULT_SAT_ID
    v = str(value).strip()
    if v in SATELLITES:
        return SATELLITES[v]
    return v


def lookup_sat_name(sat_id: str) -> Optional[str]:
    """NORAD ID → 卫星名（反查），找不到返回 None。"""
    sid = str(sat_id)
    for name, nid in SATELLITES.items():
        if nid == sid:
            return name
    return None


def load_credential(name: str) -> Optional[str]:
    """凭据解析顺序：环境变量 > sat_data/credentials.json。都没有返回 None。

    credentials.json 格式: {"SPACETRACK_USER": "...", "AMAP_KEY": "...", ...}
    该文件不应提交到 Git（sat_data/ 整体在 .gitignore 中）。
    """
    value = os.environ.get(name)
    if value:
        return value
    try:
        creds = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
        value = creds.get(name)
        return str(value) if value else None
    except (OSError, json.JSONDecodeError):
        return None


def utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def fmt_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime(TIME_FMT)


def fmt_cst(dt: datetime) -> str:
    return dt.astimezone(CST).strftime(TIME_FMT)


def parse_time(value: str, tz=UTC) -> datetime:
    """解析 'YYYY-MM-DD HH:MM:SS'（或日期）字符串，无时区信息时贴上 tz。"""
    value = str(value).strip()
    for fmt in (TIME_FMT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    raise ValueError(f"无法解析时间: {value!r}（期望 YYYY-MM-DD HH:MM:SS）")


def _prune_dir(directory: Path, ttl_days: float) -> None:
    if ttl_days <= 0 or not directory.exists():
        return
    cutoff = time.time() - ttl_days * 86400
    for entry in directory.iterdir():
        try:
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        except OSError:
            pass


def prune_outputs() -> None:
    """清理超期产物（tmp 与 results 各自按 TTL）。每次脚本启动时调用。"""
    _prune_dir(TMP_DIR, TMP_TTL_DAYS)
    _prune_dir(RESULTS_DIR, RESULTS_TTL_DAYS)


def new_output_dir(prefix: str, kind: str = "tmp") -> Path:
    """kind: 'tmp' 中间产物 | 'results' 最终结果"""
    base = RESULTS_DIR if kind == "results" else TMP_DIR
    out_dir = base / f"{utc_now().strftime('%Y%m%dT%H%M%SZ')}_{prefix}"
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def save_and_print(result: dict, out_dir: Path, filename: str) -> None:
    """结果写入产物目录并打印到 stdout，stdout JSON 中带 saved_to 路径。"""
    out_path = out_dir / filename
    result["saved_to"] = str(out_path)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
