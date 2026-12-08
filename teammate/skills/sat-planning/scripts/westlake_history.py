"""Offline single-target planning from the archived SCS-01 ephemeris."""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import numpy as np
from archive_plan import windows as archive_windows
from skyfield.api import load_file, wgs84

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sat-orbit" / "scripts"))
import orbit

CACHE = HERE / "dataset/cache/sat_data_20260730_int10s_dur48h.npz"
START = datetime(2026, 7, 31, tzinfo=timezone(timedelta(hours=8)))
LAT, LON = 30.245, 120.145
MAX_ANGLE, MIN_SUN = 10, 15
SITE = wgs84.latlon(LAT, LON)


def windows(sat, data, planets):
    for _, row in archive_windows(sat, data, planets, START, {"西湖": SITE}, MAX_ANGLE, MIN_SUN):
        yield row


def clock(seconds):
    return (START + timedelta(seconds=int(seconds))).strftime("%H:%M:%S")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["windows", "single"])
    args = parser.parse_args()
    planets = load_file(str(HERE / "dataset/de421.bsp"))
    candidates = []
    with np.load(CACHE, allow_pickle=False) as records:
        for name in sorted(set(orbit.SATELLITES) - set(orbit.COMPUTE_ONLY)):
            candidates.extend(windows(name, records[name], planets))
    candidates.sort(key=lambda row: (row[4], -row[5], row[3]))
    print("杭州西湖历史成像演示 · 2026-07-31 · 北京时间 UTC+8")
    print("湖区代表点 30.245°N、120.145°E，WGS84，按海拔 0 m。")
    print(f"筛选 SCS-01 的 10 颗成像星，离轴角≤{MAX_ANGLE}°、太阳高度角≥{MIN_SUN}°。共 {len(candidates)} 个候选窗口。")
    if args.mode == "single" and candidates:
        sat, _, _, best, angle, sun = candidates[0]
        print(f"单次推荐 {sat}，约 {clock(best)}。达标窗口中离轴角最小，最接近垂直俯拍，角度相同时优先太阳高度角较高者。")
        candidates = candidates[:1]
    if candidates:
        print("\n|卫星|窗口开始|窗口结束|最接近垂直俯拍的时刻|离轴角|太阳高度角|")
        print("|---|---|---|---|---:|---:|")
        for sat, begin, end, best, angle, sun in sorted(candidates, key=lambda row: row[1]):
            print(f"|{sat}|{clock(begin)}|{clock(end)}|{clock(best)}|{angle:.2f}°|{sun:.2f}°|")
    print(f"\n数据源为备份轨道缓存 {CACHE.name} 与 DE421。10 秒轨道样本插值到 1 秒，时间为估算。")
    print("结果仅为点目标的几何与光照机会。未核实云量、载荷状态、姿态机动、任务冲突或实际拍摄情况，也无法据此比较各星实际分辨率。")

if __name__ == "__main__":
    main()
