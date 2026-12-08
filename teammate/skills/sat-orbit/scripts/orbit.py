#!/usr/bin/env python3
"""
sat-orbit: MongoDB 轨道数据版卫星轨道分析。

该脚本废弃 TLE/SGP4 输入，直接读取 MongoDB 中已经生成的轨道数据：
  [time_ms, x_m, y_m, z_m, vx_m_s, vy_m_s, vz_m_s, orbitNumber]

子命令：
  position      任意时刻卫星位置与星下点
  track         生成星历轨迹文件（MongoDB 轨道数据）
  passes        目标过境窗口预报（含最大侧摆角约束）
  recommend     候选目标池可见性推荐
  constellation 全星座（12星）实时位置一览
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import requests
from pymongo import MongoClient
from skyfield.api import load, wgs84
from skyfield.framelib import itrs
from skyfield.positionlib import Geocentric

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (CST, COMPUTE_ONLY, SATELLITES, UTC, fmt_cst, fmt_utc,
                     lookup_sat_name, new_output_dir, parse_time,
                     prune_outputs, save_and_print, utc_now)

DATA_DIR = Path(__file__).resolve().parent / "data"
TARGETS_FILE = DATA_DIR / "targets.json"

EARTH_RADIUS_KM = 6378.137
TS = load.timescale(builtin=True)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _dt_to_ms(dt: datetime) -> int:
    return int(_ensure_utc(dt).timestamp() * 1000)


def _ms_to_dt(ms: float) -> datetime:
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=UTC)


def _sat_meta(code: str, collection: str) -> Dict[str, Any]:
    norad_id = SATELLITES.get(code)
    meta = {
        "orbit_source": "mongo",
        "satellite_name": code,
        "norad_id": norad_id,
        "mongo_code": code,
        "collection": collection,
    }
    if code in COMPUTE_ONLY:
        meta["payload_note"] = f"{code} 是计算星，无成像载荷"
    return meta


def _collection_for_time(config: MongoConfig, start: datetime) -> str:
    start = _ensure_utc(start)
    if start > datetime.now(UTC):
        response = requests.post(
            config.topology_url,
            json={"startTime": 0, "endTime": 0},
            timeout=5,
        )
        response.raise_for_status()
        data = response.json()
        collection = data.get("data")
        if not collection:
            raise ValueError(f"拓扑集合查询接口未返回 data 字段: {data}")
        return str(collection)

    return "forecast_satellite_topology_" + start.strftime("%Y%m%d")


def _skyfield_times_from_ms(time_ms: np.ndarray):
    datetimes = [_ms_to_dt(ms) for ms in time_ms]
    return TS.from_datetimes(datetimes)


def _j2000_to_ecef_and_subpoint(records: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Mongo J2000 米/米每秒记录 -> [time_ms, ECEF km..., ECEF km/s...] 与 LLA。"""
    if records.size == 0:
        return np.empty((0, 7)), np.empty((0, 4))

    records = np.asarray(records, dtype=float)
    time_ms = records[:, 0]
    time_obj = _skyfield_times_from_ms(time_ms)

    km_per_au = 149597870.7
    m_per_au = km_per_au * 1000.0
    position_au = records[:, 1:4] / m_per_au
    velocity_au_per_day = records[:, 4:7] * 86400.0 / m_per_au

    geocentric = Geocentric(position_au.T, velocity_au_per_day.T, time_obj)
    pos_ecef, vel_ecef = geocentric.frame_xyz_and_velocity(itrs)

    ecef = np.hstack([
        time_ms[:, np.newaxis],
        pos_ecef.km.T,
        vel_ecef.km_per_s.T,
    ])

    subpoint = wgs84.subpoint(geocentric)
    lla = np.vstack([
        time_ms,
        subpoint.latitude.degrees,
        subpoint.longitude.degrees,
        subpoint.elevation.km,
    ]).T
    return ecef, lla


def _linear_interpolate(records: np.ndarray, when: datetime) -> np.ndarray:
    """对单星 Mongo 记录按 UTC 时间做线性插值，返回一条记录。"""
    if records.size == 0:
        raise ValueError(f"未查询到 {_ensure_utc(when).strftime('%Y-%m-%d %H:%M:%S')} 附近轨道数据")

    records = np.asarray(records, dtype=float)
    target_ms = _dt_to_ms(when)
    times = records[:, 0]
    idx = int(np.searchsorted(times, target_ms))

    if idx < len(records) and times[idx] == target_ms:
        return records[idx]
    if idx == 0 or idx == len(records):
        first = fmt_utc(_ms_to_dt(times[0]))
        last = fmt_utc(_ms_to_dt(times[-1]))
        raise ValueError(
            f"目标时间 {fmt_utc(when)} 超出已查询数据范围: {first} ~ {last}"
        )

    before = records[idx - 1]
    after = records[idx]
    span = after[0] - before[0]
    if span <= 0:
        raise ValueError("轨道数据时间戳异常，无法插值")
    ratio = (target_ms - before[0]) / span
    return before + (after - before) * ratio


def _state_from_record(record: np.ndarray, ecef_row: np.ndarray, lla_row: np.ndarray) -> Dict[str, Any]:
    when = _ms_to_dt(record[0])
    position_eci_km = record[1:4] / 1000.0
    velocity_eci_km_s = record[4:7] / 1000.0
    speed = float(np.linalg.norm(velocity_eci_km_s))
    return {
        "time_utc": fmt_utc(when),
        "time_cst": fmt_cst(when),
        "data_time_ms": int(round(float(record[0]))),
        "subpoint": {
            "lat": round(float(lla_row[1]), 4),
            "lon": round(float(lla_row[2]), 4),
        },
        "altitude_km": round(float(lla_row[3]), 3),
        "speed_km_s": round(speed, 3),
        "position_eci_km": [round(float(x), 3) for x in position_eci_km],
        "velocity_eci_km_s": [round(float(v), 4) for v in velocity_eci_km_s],
        "position_ecef_km": [round(float(x), 3) for x in ecef_row[1:4]],
        "velocity_ecef_km_s": [round(float(v), 4) for v in ecef_row[4:7]],
        "orbit_number": int(record[7]) if len(record) > 7 and not np.isnan(record[7]) else None,
    }


@dataclass(frozen=True)
class MongoConfig:
    host: str
    port: int
    username: str
    password: str
    auth_source: str
    database: str
    topology_url: str

    @classmethod
    def from_env(cls) -> "MongoConfig":
        return cls(
            host=os.environ.get("SAT_ORBIT_MONGO_HOST", "10.107.104.53"),
            port=int(os.environ.get("SAT_ORBIT_MONGO_PORT", "27017")),
            username=os.environ.get("SAT_ORBIT_MONGO_USERNAME", "user"),
            password=os.environ.get("SAT_ORBIT_MONGO_PASSWORD", "aPP@password"),
            auth_source=os.environ.get("SAT_ORBIT_MONGO_AUTH_SOURCE", "app"),
            database=os.environ.get("SAT_ORBIT_MONGO_DATABASE", "app"),
            topology_url=os.environ.get(
                "SAT_ORBIT_TOPOLOGY_URL",
                "http://10.107.104.53:30348/apis/v1/forecast/getTopology",
            ),
        )

    def connection_string(self) -> str:
        password_encoded = self.password.replace("@", "%40")
        return (
            f"mongodb://{self.username}:{password_encoded}"
            f"@{self.host}:{self.port}"
            f"/?authSource={self.auth_source}&directConnection=true"
        )


class MongoOrbitStore:
    def __init__(self, config: MongoConfig):
        self.config = config
        self._client: Optional[MongoClient] = None
        self.last_collection: Optional[str] = None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _collection(self, start: datetime):
        collection_name = _collection_for_time(self.config, start)
        self.last_collection = collection_name
        if self._client is None:
            self._client = MongoClient(self.config.connection_string())
        db = self._client[self.config.database]
        return collection_name, db[collection_name]

    def get_records(
        self,
        codes: Sequence[str],
        start: datetime,
        end: datetime,
        step_s: int = 1,
    ) -> Dict[str, np.ndarray]:
        if step_s <= 0:
            raise ValueError("--step 必须为正整数秒")

        codes = list(dict.fromkeys(codes))
        start = _ensure_utc(start)
        end = _ensure_utc(end)
        if end < start:
            raise ValueError("结束时间早于开始时间")

        start_ms = _dt_to_ms(start)
        end_ms = _dt_to_ms(end)
        step_ms = int(step_s * 1000)
        collection_name, collection = self._collection(start)

        match: Dict[str, Any] = {
            "time": {"$gte": start_ms, "$lte": end_ms},
            "code": {"$in": codes},
        }
        pipeline: List[Dict[str, Any]] = [{"$match": match}]
        if step_ms > 1000:
            pipeline.append({
                "$match": {
                    "$expr": {
                        "$eq": [
                            {"$mod": [{"$subtract": ["$time", start_ms]}, step_ms]},
                            0,
                        ]
                    }
                }
            })
        pipeline.extend([
            {"$sort": {"code": 1, "time": 1}},
            {
                "$project": {
                    "_id": 0,
                    "time": 1,
                    "x": 1,
                    "y": 1,
                    "z": 1,
                    "xVelocity": 1,
                    "yVelocity": 1,
                    "zVelocity": 1,
                    "orbitNumber": 1,
                    "code": 1,
                }
            },
        ])

        grouped: Dict[str, List[List[float]]] = {code: [] for code in codes}
        for doc in collection.aggregate(pipeline, batchSize=1000, allowDiskUse=True):
            code = doc.get("code")
            if code not in grouped:
                continue
            try:
                grouped[code].append([
                    doc["time"],
                    doc["x"],
                    doc["y"],
                    doc["z"],
                    doc["xVelocity"],
                    doc["yVelocity"],
                    doc["zVelocity"],
                    doc.get("orbitNumber", 0),
                ])
            except KeyError as exc:
                raise ValueError(f"{collection_name} 中轨道记录缺少字段: {exc}") from exc

        result = {
            code: np.asarray(rows, dtype=float)
            for code, rows in grouped.items()
            if rows
        }
        missing = [code for code in codes if code not in result]
        if missing:
            raise ValueError(
                f"MongoDB 未查询到轨道数据: collection={collection_name}, "
                f"satellites={missing}, range={fmt_utc(start)} ~ {fmt_utc(end)}, step={step_s}s"
            )
        return result

    def get_state(self, code: str, when: datetime) -> Dict[str, Any]:
        # 多查前后 2 秒，允许非整秒输入线性插值。
        start = _ensure_utc(when) - timedelta(seconds=2)
        end = _ensure_utc(when) + timedelta(seconds=2)
        records = self.get_records([code], start, end, step_s=1)[code]
        record = _linear_interpolate(records, when)
        ecef, lla = _j2000_to_ecef_and_subpoint(record[np.newaxis, :])
        return _state_from_record(record, ecef[0], lla[0])

    def get_states(self, codes: Sequence[str], when: datetime) -> Dict[str, Dict[str, Any]]:
        # 多查前后 2 秒，允许非整秒输入线性插值。
        start = _ensure_utc(when) - timedelta(seconds=2)
        end = _ensure_utc(when) + timedelta(seconds=2)
        code2records = self.get_records(codes, start, end, step_s=1)

        rows = []
        ordered_codes = []
        for code in codes:
            rows.append(_linear_interpolate(code2records[code], when))
            ordered_codes.append(code)

        records = np.vstack(rows)
        ecef, lla = _j2000_to_ecef_and_subpoint(records)
        return {
            code: _state_from_record(record, ecef_row, lla_row)
            for code, record, ecef_row, lla_row in zip(ordered_codes, records, ecef, lla)
        }


def roll_to_min_elevation(max_roll_deg: float, altitude_km: float) -> float:
    ratio = ((EARTH_RADIUS_KM + altitude_km) / EARTH_RADIUS_KM) * math.sin(math.radians(max_roll_deg))
    if ratio >= 1.0:
        return 0.0
    return math.degrees(math.acos(ratio))


def elevation_to_roll(elevation_deg: float, altitude_km: float) -> float:
    sin_eta = (EARTH_RADIUS_KM / (EARTH_RADIUS_KM + altitude_km)) * math.cos(math.radians(elevation_deg))
    return math.degrees(math.asin(max(-1.0, min(1.0, sin_eta))))


def _target_ecef_km(lat: float, lon: float) -> np.ndarray:
    return np.asarray(wgs84.latlon(lat, lon).itrs_xyz.km, dtype=float)


def _elevations_deg(sat_ecef_km: np.ndarray, target_ecef_km: np.ndarray, lat: float, lon: float) -> np.ndarray:
    lat_rad = math.radians(lat)
    lon_rad = math.radians(lon)
    up = np.array([
        math.cos(lat_rad) * math.cos(lon_rad),
        math.cos(lat_rad) * math.sin(lon_rad),
        math.sin(lat_rad),
    ])
    rho = sat_ecef_km - target_ecef_km
    rho_norm = np.linalg.norm(rho, axis=1)
    nonzero = rho_norm > 0
    sin_elevation = np.ones(len(rho), dtype=float)
    sin_elevation[nonzero] = (rho[nonzero] / rho_norm[nonzero, np.newaxis]) @ up
    return np.degrees(np.arcsin(np.clip(sin_elevation, -1.0, 1.0)))


def _sun_elevation_at(when: datetime, lat: float, lon: float) -> float:
    when_naive = when.replace(tzinfo=None) if when.tzinfo else when
    jd = (when_naive - datetime(2000, 1, 1, 12, 0, 0)).total_seconds() / 86400 + 2451545.0
    n = jd - 2451545.0
    L = (280.460 + 0.9856474 * n) % 360
    g = (357.528 + 0.9856003 * n) % 360
    g_rad = math.radians(g)
    lam = L + 1.915 * math.sin(g_rad) + 0.020 * math.sin(2 * g_rad)
    eps = 23.439 - 0.0000004 * n
    ra = math.degrees(math.atan2(
        math.cos(math.radians(eps)) * math.sin(math.radians(lam)),
        math.cos(math.radians(lam))))
    dec = math.degrees(math.asin(math.sin(math.radians(eps)) * math.sin(math.radians(lam))))
    jd0 = int(jd - 0.5) + 0.5
    T0 = (jd0 - 2451545.0) / 36525.0
    gmst = (280.46061837 + 360.98564736629 * (jd - jd0)
            + 0.000387933 * T0 * T0 - T0 * T0 * T0 / 38710000) % 360
    lmst = (gmst + lon) % 360
    ha = (lmst - ra) % 360
    if ha > 180:
        ha -= 360
    sin_alt = (math.sin(math.radians(dec)) * math.sin(math.radians(lat))
               + math.cos(math.radians(dec)) * math.cos(math.radians(lat)) * math.cos(math.radians(ha)))
    return round(math.degrees(math.asin(max(-1.0, min(1.0, sin_alt)))), 2)


def do_position(store: MongoOrbitStore, code: str, when: datetime) -> Dict[str, Any]:
    state = store.get_state(code, when)
    collection = store.last_collection or _collection_for_time(store.config, when)
    return {**_sat_meta(code, collection), **state}


def do_track(
    store: MongoOrbitStore,
    code: str,
    start: datetime,
    hours: float,
    step_s: int,
    run_dir: Path,
) -> Dict[str, Any]:
    end = _ensure_utc(start) + timedelta(hours=hours)
    records = store.get_records([code], start, end, step_s=step_s)[code]
    ecef, lla = _j2000_to_ecef_and_subpoint(records)
    eph_path = run_dir / "ephemeris.txt"
    samples: List[Dict[str, Any]] = []

    with open(eph_path, "w", encoding="utf-8") as f:
        for idx, row in enumerate(records):
            dt = _ms_to_dt(row[0])
            f.write(
                f"{dt.strftime('%Y %m %d %H %M %S')} "
                f"{row[1]:.2f} {row[2]:.2f} {row[3]:.2f} "
                f"{row[4]:.2f} {row[5]:.2f} {row[6]:.2f}\n"
            )
            if idx % max(1, int(3600 / step_s)) == 0:
                samples.append({
                    "time_utc": fmt_utc(dt),
                    "lat": round(float(lla[idx, 1]), 3),
                    "lon": round(float(lla[idx, 2]), 3),
                    "alt_km": round(float(lla[idx, 3]), 1),
                })

    collection = store.last_collection or _collection_for_time(store.config, start)
    return {
        **_sat_meta(code, collection),
        "start_utc": fmt_utc(start),
        "end_utc": fmt_utc(end),
        "step_seconds": step_s,
        "points": int(len(records)),
        "ephemeris_file": str(eph_path),
        "ephemeris_format": "Y m d H M S x_m y_m z_m vx_ms vy_ms vz_ms (MongoDB J2000)",
        "hourly_subpoints": samples,
    }


@dataclass(frozen=True)
class PassScanContext:
    code: str
    start: datetime
    end: datetime
    hours: float
    scan_step_s: int
    records: np.ndarray
    ecef: np.ndarray
    lla: np.ndarray
    altitude_km: float
    collection: str


def prepare_pass_scan(
    store: MongoOrbitStore,
    code: str,
    start: datetime,
    hours: float,
    scan_step_s: int,
) -> PassScanContext:
    end = _ensure_utc(start) + timedelta(hours=hours)
    records = store.get_records([code], start, end, step_s=scan_step_s)[code]
    ecef, lla = _j2000_to_ecef_and_subpoint(records)
    altitude_km = float(np.nanmedian(lla[:, 3]))
    collection = store.last_collection or _collection_for_time(store.config, start)
    return PassScanContext(
        code=code,
        start=_ensure_utc(start),
        end=end,
        hours=hours,
        scan_step_s=scan_step_s,
        records=records,
        ecef=ecef,
        lla=lla,
        altitude_km=altitude_km,
        collection=collection,
    )


def find_passes(
    ctx: PassScanContext,
    lat: float,
    lon: float,
    max_roll_deg: float,
    min_elevation_deg: float,
) -> Dict[str, Any]:
    equiv_elevation = roll_to_min_elevation(max_roll_deg, ctx.altitude_km)
    threshold = max(equiv_elevation, min_elevation_deg)
    target_ecef = _target_ecef_km(lat, lon)
    elevations = _elevations_deg(ctx.ecef[:, 1:4], target_ecef, lat, lon)

    above = elevations >= threshold
    windows: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(above):
        if not above[idx]:
            idx += 1
            continue
        start_idx = idx
        while idx + 1 < len(above) and above[idx + 1]:
            idx += 1
        end_idx = idx
        segment = elevations[start_idx:end_idx + 1]
        best_idx = start_idx + int(np.argmax(segment))

        rise = _ms_to_dt(ctx.records[start_idx, 0])
        best = _ms_to_dt(ctx.records[best_idx, 0])
        set_time = _ms_to_dt(ctx.records[end_idx, 0])
        max_elevation = float(elevations[best_idx])
        best_altitude = float(ctx.lla[best_idx, 3])

        windows.append({
            "start_time_utc": fmt_utc(rise),
            "best_time_utc": fmt_utc(best),
            "best_time_cst": fmt_cst(best),
            "end_time_utc": fmt_utc(set_time),
            "duration_seconds": int((set_time - rise).total_seconds()),
            "max_elevation_deg": round(max_elevation, 2),
            "required_roll_deg": round(elevation_to_roll(max_elevation, best_altitude), 2),
            "sun_elevation_deg": _sun_elevation_at(best, lat, lon),
        })
        idx += 1

    return {
        "target": {"lat": lat, "lon": lon},
        "search_start_utc": fmt_utc(ctx.start),
        "search_hours": ctx.hours,
        "constraints": {
            "max_roll_deg": max_roll_deg,
            "equivalent_min_elevation_deg": round(equiv_elevation, 2),
            "applied_elevation_threshold_deg": round(threshold, 2),
            "satellite_altitude_km": round(ctx.altitude_km, 1),
            "scan_step_seconds": ctx.scan_step_s,
        },
        "windows": windows,
    }


def do_passes(store: MongoOrbitStore, code: str, args, start: datetime) -> Dict[str, Any]:
    ctx = prepare_pass_scan(store, code, start, args.hours, args.scan_step)
    result = find_passes(
        ctx, args.lat, args.lon, args.max_roll_deg, args.min_elevation,
    )
    if args.name:
        result["target"]["name"] = args.name
    return {**_sat_meta(code, ctx.collection), **result}


def do_recommend(store: MongoOrbitStore, code: str, args, start: datetime) -> Dict[str, Any]:
    if args.targets_file:
        pool = json.loads(Path(args.targets_file).read_text(encoding="utf-8"))
        if not isinstance(pool, dict):
            raise ValueError("targets 文件必须是 {名称: [lat, lon]} 对象")
    else:
        all_pools = json.loads(TARGETS_FILE.read_text(encoding="utf-8"))
        scope = "domestic" if args.scope in {"domestic", "china", "cn", "国内", "中国"} else "global"
        pool = all_pools[scope]

    ctx = prepare_pass_scan(store, code, start, args.hours, args.scan_step)
    recommendations = []
    for name, coords in pool.items():
        lat, lon = float(coords[0]), float(coords[1])
        res = find_passes(
            ctx, lat, lon, args.max_roll_deg, args.min_elevation,
        )
        if res["windows"]:
            recommendations.append({
                "target": name,
                "latitude": lat,
                "longitude": lon,
                "pass_count": len(res["windows"]),
                "first_window": res["windows"][0],
                "windows": res["windows"],
            })

    recommendations.sort(key=lambda r: r["first_window"]["best_time_utc"])
    truncated = 0
    if args.max_candidates > 0:
        truncated = max(0, len(recommendations) - args.max_candidates)
        recommendations = recommendations[:args.max_candidates]

    current_time = _ms_to_dt(ctx.records[0, 0])
    current_subpoint = {
        "lat": round(float(ctx.lla[0, 1]), 4),
        "lon": round(float(ctx.lla[0, 2]), 4),
        "time_utc": fmt_utc(current_time),
    }
    return {
        **_sat_meta(code, ctx.collection),
        "search_start_utc": fmt_utc(start),
        "search_hours": args.hours,
        "scope": args.targets_file or args.scope,
        "max_roll_deg": args.max_roll_deg,
        "current_subpoint": current_subpoint,
        "recommendations": recommendations,
        "truncated_candidates": truncated,
    }


def _region_name(lat: float, lon: float) -> str:
    if lon > 180.0:
        lon -= 360.0
    if lat >= 78:
        return "北极地区"
    if lat < -60:
        return "南极地区"
    if 73 <= lon <= 135 and 20 <= lat <= 53:
        return "中国"
    if 35 <= lat <= 71 and -10 <= lon <= 40:
        return "欧洲"
    if 20 <= lat <= 71 and 40 <= lon <= 180:
        return "亚洲"
    if -35 <= lat <= 37 and -20 <= lon <= 55:
        return "非洲"
    if 15 <= lat <= 72 and -170 <= lon <= -50:
        return "北美洲"
    if -55 <= lat <= 15 and -80 <= lon <= -35:
        return "南美洲"
    if -45 <= lat <= -10 and 110 <= lon <= 155:
        return "澳大利亚"
    if -60 <= lat <= 60 and (lon > 155 or lon < -90):
        return "太平洋"
    if -60 <= lat <= 30 and 20 <= lon <= 120:
        return "印度洋"
    if -60 <= lat <= 60 and -50 <= lon <= 20:
        return "大西洋"
    return f"N{lat:.0f}°" if lat >= 0 else f"S{abs(lat):.0f}°"


def do_constellation(store: MongoOrbitStore, start: datetime) -> Dict[str, Any]:
    codes = sorted(SATELLITES.keys(), key=lambda n: int(n.split("-")[-1]))
    positions = []
    states = store.get_states(codes, start)
    collection = store.last_collection or _collection_for_time(store.config, start)

    for code in codes:
        pos = states[code]
        sub = pos["subpoint"]
        entry = {
            "satellite_name": code,
            "norad_id": SATELLITES.get(code),
            "role": "计算" if code in COMPUTE_ONLY else "光学成像",
            "subpoint": sub,
            "region_name": _region_name(sub["lat"], sub["lon"]),
            "altitude_km": pos["altitude_km"],
            "speed_km_s": pos["speed_km_s"],
            "orbit_source": "mongo",
            "collection": collection,
        }
        if code in COMPUTE_ONLY:
            entry["payload_note"] = f"{code} 是计算星，无成像载荷"
        positions.append(entry)

    return {
        "orbit_source": "mongo",
        "collection": collection,
        "time_utc": fmt_utc(start),
        "time_cst": fmt_cst(start),
        "satellite_count": len(SATELLITES),
        "positions": positions,
        "errors": None,
        "missing_count": 0,
    }


def resolve_sat_code(value: Optional[str]) -> str:
    """接受 SCS-01-03、03、63986 等输入，统一返回 MongoDB code。"""
    if not value:
        return "SCS-01-03"
    v = str(value).strip()
    if v in SATELLITES:
        return v
    if v.isdigit():
        if len(v) <= 2:
            return f"SCS-01-{int(v):02d}"
        sat_name = lookup_sat_name(v)
        if sat_name:
            return sat_name
    raise ValueError(f"未知卫星标识: {value!r}，期望 SCS-01-03、03 或 NORAD ID")


def resolve_start(args) -> datetime:
    value = getattr(args, "time", None) or getattr(args, "start", None)
    if not value or str(value).lower() == "now":
        return utc_now()
    return parse_time(value, CST if getattr(args, "cst", False) else UTC).astimezone(UTC)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="卫星轨道分析（MongoDB 轨道数据版）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("position", help="任意时刻卫星位置与星下点")
    p.add_argument("--sat-id", default=None, help="卫星名(SCS-01-01~12)、编号(01~12)或 NORAD ID")
    p.add_argument("--time", default="now", help='UTC 时间 "YYYY-MM-DD HH:MM:SS" 或 now')
    p.add_argument("--cst", action="store_true", help="--time 按北京时间(CST)解释")

    p = sub.add_parser("track", help="生成星历轨迹文件")
    p.add_argument("--sat-id", default=None, help="卫星名(SCS-01-01~12)、编号(01~12)或 NORAD ID")
    p.add_argument("--start", default="now")
    p.add_argument("--cst", action="store_true")
    p.add_argument("--hours", type=float, default=24)
    p.add_argument("--step", type=int, default=60, help="采样步长（秒）")

    p = sub.add_parser("passes", help="目标过境窗口预报")
    p.add_argument("--sat-id", default=None, help="卫星名(SCS-01-01~12)、编号(01~12)或 NORAD ID")
    p.add_argument("--lat", type=float, required=True)
    p.add_argument("--lon", type=float, required=True)
    p.add_argument("--name", default=None, help="目标名称（仅用于输出标注）")
    p.add_argument("--start", default="now")
    p.add_argument("--cst", action="store_true")
    p.add_argument("--hours", type=float, default=72)
    p.add_argument("--max-roll-deg", type=float, default=10.0, help="最大侧摆角（度）")
    p.add_argument("--min-elevation", type=float, default=0.0, help="额外最小仰角约束（度）")
    p.add_argument("--scan-step", type=int, default=1, help="过境扫描步长（秒）")

    p = sub.add_parser("recommend", help="候选目标池可见性推荐")
    p.add_argument("--sat-id", default=None, help="卫星名(SCS-01-01~12)、编号(01~12)或 NORAD ID")
    p.add_argument("--scope", default="domestic", help="domestic | global")
    p.add_argument("--targets-file", default=None, help="自定义目标池 JSON {名称: [lat, lon]}")
    p.add_argument("--start", default="now")
    p.add_argument("--cst", action="store_true")
    p.add_argument("--hours", type=float, default=72)
    p.add_argument("--max-roll-deg", type=float, default=10.0)
    p.add_argument("--min-elevation", type=float, default=0.0)
    p.add_argument("--max-candidates", type=int, default=10)
    p.add_argument("--scan-step", type=int, default=1, help="过境扫描步长（秒）")

    p = sub.add_parser("constellation", help="全星座实时位置一览")
    p.add_argument("--time", default="now")
    p.add_argument("--cst", action="store_true")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    prune_outputs()

    store = MongoOrbitStore(MongoConfig.from_env())
    started = time.time()
    try:
        start = resolve_start(args)
        if args.cmd == "constellation":
            run_dir = new_output_dir("orbit-mongo-constellation", "tmp")
            result = do_constellation(store, start)
            save_and_print(result, run_dir, "constellation.json")
            return

        code = resolve_sat_code(args.sat_id)
        run_dir = new_output_dir(f"orbit-mongo-{args.cmd}", "tmp")
        if args.cmd == "position":
            result = do_position(store, code, start)
        elif args.cmd == "track":
            result = do_track(store, code, start, args.hours, args.step, run_dir)
        elif args.cmd == "passes":
            result = do_passes(store, code, args, start)
        else:
            result = do_recommend(store, code, args, start)

        result["elapsed_seconds"] = round(time.time() - started, 3)
        save_and_print(result, run_dir, f"{args.cmd}.json")
    finally:
        store.close()


if __name__ == "__main__":
    main()
