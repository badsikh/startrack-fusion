"""Offline multi-target planning from the archived SCS-01 ephemeris."""

import argparse
import csv
import json
from itertools import product
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import numpy as np
from scipy.interpolate import CubicHermiteSpline
from skyfield.api import load_file, wgs84

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sat-orbit" / "scripts"))
import orbit


def windows(sat, data, planets, start, sites, max_angle, min_sun):
    seconds = data[:, 0] / 1000 - start.timestamp()
    if (
        seconds[0] > 0
        or seconds[-1] < 86400
        or not np.all(np.diff(seconds) == 10)
        or not np.isfinite(data).all()
    ):
        raise ValueError(f"{sat} 缓存缺失或时间不连续")
    # At this orbit altitude, a 30° look is within 800 km slant range.
    # A 60 s grid adds at most 30 s of motion (<270 km) to the nearest sample.
    coarse = data[::6]
    ecef, lla = orbit._j2000_to_ecef_and_subpoint(coarse)
    if not (
        np.all((lla[:, 3] > 300) & (lla[:, 3] < 650))
        and np.max(np.linalg.norm(ecef[:, 4:7], axis=1)) < 9
    ):
        raise ValueError(f"{sat} 超出演示粗筛适用轨道范围")
    for label, site in sites.items():
        target = site.itrs_xyz.km
        near = seconds[::6][np.linalg.norm(ecef[:, 1:4] - target, axis=1) < 1150]
        for row in refine(
            sat, data, seconds, near, start, planets, site, max_angle, min_sun
        ):
            yield label, row


def refine(sat, data, seconds, near, start, planets, site, max_angle, min_sun):
    target = site.itrs_xyz.km
    grid = np.unique(near.astype(int)[:, None] + np.arange(-35, 36))
    grid = grid[(grid >= 0) & (grid < 86400)]
    if not grid.size:
        return
    curve = CubicHermiteSpline(seconds, data[:, 1:4], data[:, 4:7], extrapolate=False)
    times = (grid + start.timestamp()) * 1000
    rows = np.column_stack((times, curve(grid), curve(grid, 1)))
    ecef, lla = orbit._j2000_to_ecef_and_subpoint(rows)
    lat, lon = np.deg2rad(lla[:, 1:3]).T
    nadir = -np.column_stack(
        (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
    )
    ray = target - ecef[:, 1:4]
    cos_angle = np.sum(nadir * ray, axis=1) / np.linalg.norm(ray, axis=1)
    angle = np.rad2deg(np.arccos(np.clip(cos_angle, -1, 1)))
    observer = planets["earth"] + site
    t = orbit._skyfield_times_from_ms(times)
    sun = observer.at(t).observe(planets["sun"]).apparent().altaz()[0].degrees
    eligible = np.flatnonzero((angle <= max_angle) & (sun >= min_sun))
    for group in np.split(eligible, np.where(np.diff(grid[eligible]) != 1)[0] + 1):
        if group.size:
            best = group[np.argmin(angle[group])]
            yield (
                sat,
                grid[group[0]],
                grid[group[-1]],
                grid[best],
                angle[best],
                sun[best],
            )


CST = timezone(timedelta(hours=8))
DATA = HERE / "dataset"
# Pick one complete, continuous archive per Beijing calendar day.
DAYS = {
    "2026-07-09": "20260708_int10s_dur48h",
    "2026-07-31": "20260730_int10s_dur48h",
    "2026-08-01": "20260731_int10s_dur72h",
    "2026-08-02": "20260731_int10s_dur72h",
    "2026-08-05": "20260804_int10s_dur48h",
    "2026-08-06": "20260805_int10s_dur48h",
}
IMAGING = sorted(set(orbit.SATELLITES) - set(orbit.COMPUTE_ONLY))


def site_for(name):
    if "," in name:
        lat, lon = map(float, name.split(","))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("纬度或经度超出范围")
        return wgs84.latlon(lat, lon)
    places = json.loads(orbit.TARGETS_FILE.read_text())
    for pool in places.values():
        if name.removesuffix("市") in pool:
            return wgs84.latlon(*pool[name.removesuffix("市")])
    csv_path = HERE.parents[1] / "sat-fetch/scripts/data/ok_geo_lite.csv"
    with csv_path.open(encoding="utf-8-sig") as file:
        matches = {
            r["geo"]
            for r in csv.DictReader(file)
            if r["geo"]
            and (
                r["name"] in (name, name + "市")
                or r["ext_path"].replace(" ", "") == name
            )
        }
    if not matches:
        raise ValueError(f"本地地名库未收录“{name}”。请提供该地点的 WGS84 纬度,经度。")
    if len(matches) > 1:
        raise ValueError(f"“{name}”有多个同名地点。请补充省、市、区，或提供纬度,经度。")
    lon, lat = map(float, matches.pop().split())
    return wgs84.latlon(lat, lon)


def clock(sec):
    h, m = divmod(int(sec), 3600)
    m, s = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02}"


def schedule(options, gap):
    # Exhaustive selection for <=3 targets. One best instant per window.
    best_score, best = None, []
    for choice in product(*([None, *rows] for rows in options.values())):
        chosen = [(k, r) for k, r in zip(options, choice) if r is not None]
        if any(
            a[0] == b[0] and abs(a[3] - b[3]) < gap
            for i, (_, a) in enumerate(chosen)
            for _, b in chosen[:i]
        ):
            continue
        score = (
            -len(chosen),
            sum(r[4] for _, r in chosen),
            -sum(r[5] for _, r in chosen),
        )
        if best_score is None or score < best_score:
            best_score, best = score, chosen
    return best


def plan(args, records, start):
    sites = {name: site_for(name) for name in args.target}
    if not 1 <= len(sites) <= 3:
        raise ValueError("请给出 1 至 3 个目标")
    if args.sat and args.sat not in IMAGING:
        raise ValueError("计算星无成像载荷")
    sats = [args.sat] if args.sat else IMAGING
    options = {label: [] for label in sites}
    planets = load_file(str(DATA / "de421.bsp"))
    for sat in sats:
        for label, row in windows(
            sat, records[sat], planets, start, sites, args.angle, args.sun
        ):
            options[label].append(row)
    print(f"## 历史成像规划 · {args.date} · 北京时间")
    for label, site in sites.items():
        print(
            f"{label}（纬度 {site.latitude.degrees:.4f}°，经度 {site.longitude.degrees:.4f}°）共 {len(options[label])} 个候选窗口。"
        )
    print(
        f"评估 {len(sats)} 颗成像星，离轴角 ≤ {args.angle:g}°，太阳高度角 ≥ {args.sun:g}°。"
    )
    if args.mode == "single":
        selected = schedule(options, args.gap)
        if len(sites) > 1:
            print(
                f"联合排程覆盖 {len(selected)}/{len(sites)} 个目标。每窗取最小离轴角时刻，同星拍摄至少间隔 {args.gap} 秒（演示假设）。先覆盖最多目标，再最小化总离轴角。"
            )
            for label in sites:
                if options[label] and label not in dict(selected):
                    print(f"{label} 因同星间隔约束未排入本次计划。")
        elif selected:
            _, row = selected[0]
            print(
                f"单次推荐 {row[0]}，约 {clock(row[3])}。在达标窗口中离轴角最小，最接近垂直俯拍。角度相同时优先太阳高度角较高者。"
            )
    else:
        selected = [(k, r) for k, rows in options.items() for r in rows]
    if selected:
        print("\n|目标|卫星|窗口开始|窗口结束|建议时刻|离轴角|太阳高度角|")
        print("|---|---|---|---|---|---:|---:|")
        for label, (sat, a, b, t, angle, sun) in sorted(
            selected, key=lambda x: x[1][3]
        ):
            print(
                f"|{label}|{sat}|{clock(a)}|{clock(b)}|{clock(t)}|{angle:.2f}°|{sun:.2f}°|"
            )
    else:
        print("当前约束下无可推荐窗口。")
    print("\n地名取备份代表点，按 WGS84、海拔 0 m 估算。光照采用 DE421。")
    print(
        "仅评估点目标几何与光照，未核实云量、姿态机动、载荷状态、外部任务冲突或实际拍摄。"
    )


def positions(args, records, start):
    at = datetime.strptime(args.time, "%H:%M:%S").time()
    instant = datetime.combine(start.date(), at, CST)
    print(f"## 历史星下点 · {args.date} {args.time} · 北京时间")
    print("|卫星|纬度|经度|高度 km|\n|---|---:|---:|---:|")
    for sat in [args.sat] if args.sat else sorted(orbit.SATELLITES):
        row = orbit._linear_interpolate(records[sat], instant)
        _, lla = orbit._j2000_to_ecef_and_subpoint(row[None, :])
        _, lat, lon, alt = lla[0]
        print(f"|{sat}|{lat:.4f}°|{lon:.4f}°|{alt:.2f}|")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["windows", "single", "position"])
    parser.add_argument("--date", required=True, choices=DAYS)
    parser.add_argument("--time", default="12:00:00")
    parser.add_argument("--sat", choices=sorted(orbit.SATELLITES))
    parser.add_argument("--target", action="append", default=[])
    parser.add_argument("--angle", type=float, default=10)
    parser.add_argument("--sun", type=float, default=15)
    parser.add_argument("--gap", type=int, default=120)
    args = parser.parse_args()
    if not (0 < args.angle <= 30 and 0 <= args.sun <= 90 and args.gap > 0):
        parser.error(
            "视角上限须为 0–30°（大于 0），太阳高度角下限为 0–90°，同星最短间隔为正数秒。"
        )
    start = datetime.fromisoformat(args.date).replace(tzinfo=CST)
    cache = DATA / "cache" / ("sat_data_" + DAYS[args.date] + ".npz")
    with np.load(cache, allow_pickle=False) as records:
        try:
            (positions if args.mode == "position" else plan)(args, records, start)
        except ValueError as err:
            parser.error(str(err))
    print(
        f"数据源为备份轨道缓存 {cache.name}（含预报）。10 秒样本插值，秒级时刻与位置均为估算。"
    )


if __name__ == "__main__":
    main()
