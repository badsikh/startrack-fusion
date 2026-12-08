#!/usr/bin/env python3
"""
sat-fetch: 卫星地面信息获取（自包含，仅依赖 requests + 标准库）。

子命令：
  geocode  地名/坐标文本 → 经纬度（高德 → 离线 CSV 降级）
  weather  彩云逐小时云量预报
  altitude open-meteo 海拔
  all      并发拉全套（geocode + weather + altitude）
  sats     列出已注册的 SCS-01 星座成员（名→NORAD）

默认成像星 SCS-01-03；SCS-01-01/02 是计算星，无成像载荷。

凭据解析顺序：环境变量 > <数据目录>/credentials.json（不入库）：
  AMAP_KEY / CAIYUN_TOKEN

示例：
  python3 fetch.py geocode "浙江省杭州市西湖区西湖"
  python3 fetch.py all "宁波港口" --region "浙江省,宁波市,北仑区"
"""
from __future__ import annotations

import argparse
import csv
import os
import re
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

warnings.filterwarnings("ignore")  # 屏蔽 urllib3/LibreSSL 等环境噪音告警
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (DEFAULT_SAT_ID, DEFAULT_SAT_NAME, SATELLITES, COMPUTE_ONLY,
                     fmt_cst, fmt_utc, load_credential, new_output_dir,
                     prune_outputs, resolve_sat_id, save_and_print, utc_now)

DATA_DIR = Path(__file__).resolve().parent / "data"
OFFLINE_CSV = DATA_DIR / "ok_geo_lite.csv"

# ── API 配置（凭据见 _common.load_credential，代码中不存密钥） ──────
AMAP_KEY = load_credential("AMAP_KEY")
AMAP_URL = "https://restapi.amap.com/v3/geocode/geo"
CAIYUN_TOKEN = load_credential("CAIYUN_TOKEN")
CAIYUN_URL = "https://api.caiyunapp.com/v2.6/{token}/{lon},{lat}/hourly"
ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"

# 默认成像星 SCS-01-03（NORAD 63986），可用 SAT_DEFAULT_NORAD_ID 覆盖（接受名字或 NORAD）
DEFAULT_SAT_ID = resolve_sat_id(os.environ.get("SAT_DEFAULT_NORAD_ID"))


# ── 坐标直输解析 ──────────────────────────────────────────────────

def _validate_coords(lat: float, lon: float) -> Optional[Dict[str, float]]:
    if -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
        return {"lat": lat, "lon": lon}
    return None


def _coords_from_pair(first: float, second: float, order_hint: Optional[str] = None):
    if abs(first) > 90 and abs(second) <= 90:
        return _validate_coords(second, first)
    if abs(second) > 90 and abs(first) <= 90:
        return _validate_coords(first, second)
    if order_hint == "lon_lat":
        return _validate_coords(second, first)
    return _validate_coords(first, second)


def extract_coords_from_text(text: str) -> Optional[Dict[str, float]]:
    """用户直输经纬度时跳过地名解析。"""
    value = str(text or "").strip()
    if not value:
        return None
    lon_m = re.search(r"(?:经度|longitude|lon|lng)\s*[:：=]?\s*([-+]?\d+(?:\.\d+)?)", value, re.I)
    lat_m = re.search(r"(?:纬度|latitude|lat)\s*[:：=]?\s*([-+]?\d+(?:\.\d+)?)", value, re.I)
    if lat_m and lon_m:
        return _validate_coords(float(lat_m.group(1)), float(lon_m.group(1)))
    pair_m = re.search(
        r"(?:经纬度|坐标|coordinates?|lnglat|lonlat)[^\d+\-]*([-+]?\d+(?:\.\d+)?)[^\d+\-]+([-+]?\d+(?:\.\d+)?)",
        value, re.I)
    if pair_m:
        hint = "lon_lat" if re.search(r"经纬度|坐标|lnglat|lonlat", value, re.I) else None
        return _coords_from_pair(float(pair_m.group(1)), float(pair_m.group(2)), hint)
    return None


# ── geocode ──────────────────────────────────────────────────────

def geocode_amap(address: str) -> Optional[Dict[str, float]]:
    if not AMAP_KEY:
        print("[warn] 未配置 AMAP_KEY（环境变量或 credentials.json），跳过高德", file=sys.stderr)
        return None
    resp = requests.get(AMAP_URL, params={"key": AMAP_KEY, "address": address, "output": "json"},
                        timeout=5)
    resp.raise_for_status()
    data = resp.json()
    if data.get("status") == "1" and int(data.get("count", 0)) > 0:
        lng, lat = data["geocodes"][0]["location"].split(",")
        return _validate_coords(float(lat), float(lng))
    return None


def geocode_offline(admin_region: List[str]) -> Optional[Dict[str, float]]:
    """离线 CSV 兜底：完整行政路径精确匹配优先，否则取最深层级地名匹配。"""
    regions = [r for r in admin_region if r]
    if not regions or not OFFLINE_CSV.exists():
        return None
    full_target = "".join(regions).replace(" ", "")
    fallback_rank = {region: (len(regions) - i) for i, region in enumerate(regions)}
    best, best_rank = None, 0
    with open(OFFLINE_CSV, encoding="utf-8") as f:
        for row in csv.DictReader(f):
            geo = row.get("geo", "")
            if not geo:
                continue
            if row.get("ext_path", "").replace(" ", "") == full_target:
                lon_s, lat_s = geo.split()
                return _validate_coords(float(lat_s), float(lon_s))
            rank = fallback_rank.get(row.get("name", ""), 0)
            if rank > best_rank:
                lon_s, lat_s = geo.split()
                best, best_rank = _validate_coords(float(lat_s), float(lon_s)), rank
    return best


def do_geocode(address: str, admin_region: List[str]) -> Dict[str, Any]:
    direct = extract_coords_from_text(address)
    if direct:
        return {**direct, "source": "direct_input", "address": address}
    full_address = "".join(admin_region) + address
    try:
        coords = geocode_amap(full_address)
        if coords:
            return {**coords, "source": "amap", "address": full_address}
    except Exception as exc:
        print(f"[warn] 高德地理编码失败: {exc}", file=sys.stderr)
    coords = geocode_offline(admin_region or [address])
    if coords:
        return {**coords, "source": "offline_csv", "address": full_address}
    return {"lat": None, "lon": None, "source": "failed", "address": full_address,
            "error": "所有定位手段均失败"}


# ── weather / altitude ───────────────────────────────────────────

def do_weather(lat: float, lon: float, hours: int = 72) -> Dict[str, Any]:
    if not CAIYUN_TOKEN:
        return {"lat": lat, "lon": lon, "time_stamp_utc": [], "cloud_cover": [],
                "error": "未配置 CAIYUN_TOKEN（环境变量或 credentials.json）"}
    try:
        resp = requests.get(CAIYUN_URL.format(token=CAIYUN_TOKEN, lat=lat, lon=lon),
                            params={"hourlysteps": hours}, timeout=10)
        resp.raise_for_status()
        cloudrate = resp.json().get("result", {}).get("hourly", {}).get("cloudrate", [])
    except Exception as exc:
        # 天气失败不阻断主流程：返回空序列，规划侧按"云量未知"处理
        return {"lat": lat, "lon": lon, "time_stamp_utc": [], "cloud_cover": [],
                "error": f"天气获取失败: {exc}"}
    times_utc, values = [], []
    for entry in cloudrate:
        dt = datetime.fromisoformat(entry["datetime"].replace("Z", "+00:00"))
        times_utc.append(fmt_utc(dt))
        values.append(entry["value"])
    # 补齐时间戳 + null 云量到请求的小时数（下游按"超出预报范围"处理）
    if values and len(values) < hours:
        last_dt = datetime.fromisoformat(cloudrate[-1]["datetime"].replace("Z", "+00:00"))
        for i in range(hours - len(values)):
            times_utc.append(fmt_utc(last_dt + timedelta(hours=i + 1)))
            values.append(None)
        result = {"lat": lat, "lon": lon, "time_stamp_utc": times_utc, "cloud_cover": values,
                  "forecast_hours": len(cloudrate), "requested_hours": hours}
    else:
        result = {"lat": lat, "lon": lon, "time_stamp_utc": times_utc, "cloud_cover": values}
    return result


def do_altitude(lat: float, lon: float) -> float:
    resp = requests.get(ELEVATION_URL, params={"latitude": lat, "longitude": lon}, timeout=10)
    resp.raise_for_status()
    return float(resp.json().get("elevation", [0.0])[0])


# ── all（并发聚合） ───────────────────────────────────────────────

def do_all(address: str, admin_region: List[str], hours: int) -> Dict[str, Any]:
    coords = do_geocode(address, admin_region)
    if coords.get("lat") is None:
        return {"status": "failed", "stage": "geocode", "detail": coords}
    lat, lon = coords["lat"], coords["lon"]

    results: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    tasks = {
        "weather": lambda: do_weather(lat, lon, hours),
        "altitude": lambda: do_altitude(lat, lon),
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {name: pool.submit(fn) for name, fn in tasks.items()}
        for name, fut in futures.items():
            try:
                results[name] = fut.result()
            except Exception as exc:
                errors[name] = str(exc)

    weather = results.get("weather", {"time_stamp_utc": [], "cloud_cover": []})
    out = {
        "status": "success",
        "target": "".join(admin_region) + address,
        "coords": {"lat": lat, "lon": lon, "source": coords["source"]},
        "lla": [lat, lon, results.get("altitude", 0.0)],
        "weather": weather,
        "generated_at_utc": fmt_utc(utc_now()),
        "generated_at_cst": fmt_cst(utc_now()),
        "fetch_errors": errors,
    }
    return out


# ── CLI ──────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="卫星地面信息获取")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("geocode", help="地名→经纬度")
    p.add_argument("address")
    p.add_argument("--region", default="", help="行政区划，逗号分隔，如 浙江省,杭州市,西湖区")

    p = sub.add_parser("weather", help="逐小时云量预报")
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)
    p.add_argument("--hours", type=int, default=48)

    p = sub.add_parser("altitude", help="海拔查询")
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)

    p = sub.add_parser("all", help="并发拉全套地面数据")
    p.add_argument("address")
    p.add_argument("--region", default="")
    p.add_argument("--hours", type=int, default=48)

    sub.add_parser("sats", help="列出 SCS-01 星座成员")

    args = parser.parse_args()
    prune_outputs()
    out_dir = new_output_dir(f"fetch-{args.cmd}", "tmp")
    region = [r.strip() for r in getattr(args, "region", "").split(",") if r.strip()]

    if args.cmd == "geocode":
        result = do_geocode(args.address, region)
    elif args.cmd == "weather":
        result = do_weather(args.lat, args.lon, args.hours)
    elif args.cmd == "altitude":
        result = {"lat": args.lat, "lon": args.lon, "altitude_m": do_altitude(args.lat, args.lon)}
    elif args.cmd == "sats":
        result = {
            "default": {"name": DEFAULT_SAT_NAME, "norad_id": DEFAULT_SAT_ID},
            "compute_only": sorted(COMPUTE_ONLY),
            "satellites": [{"name": n, "norad_id": SATELLITES[n],
                            "role": "compute" if n in COMPUTE_ONLY else "imaging"}
                           for n in sorted(SATELLITES)],
        }
    else:
        result = do_all(args.address, region, args.hours)

    save_and_print(result, out_dir, f"{args.cmd}.json")


if __name__ == "__main__":
    main()
