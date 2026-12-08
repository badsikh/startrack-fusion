"""Discover the dated, read-only orbital inputs in the teammate's deployment."""
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from hashlib import sha256
import math
import re
import json
import os
import sys

TEAM = Path(os.environ.get("STARTRACK_TEAM_ROOT", Path(__file__).resolve().parents[1] / "teammate")).resolve()
sys.path.insert(0, str(TEAM))
from startrack.sources import read_tle

SKILLS = Path(os.environ.get("STARTRACK_SKILLS_DIR", TEAM / "skills" if (TEAM / "skills").is_dir() else TEAM / "state/workspaces/guihua/skills"))
DATA = SKILLS / "sat-planning/scripts/dataset"
# The dates chosen by the teammate's archive_plan.DAYS are complete Beijing days.
ARCHIVES = {
    "2026-07-09": "20260708_int10s_dur48h",
    "2026-07-31": "20260730_int10s_dur48h",
    "2026-08-01": "20260731_int10s_dur72h",
    "2026-08-02": "20260731_int10s_dur72h",
    "2026-08-05": "20260804_int10s_dur48h",
    "2026-08-06": "20260805_int10s_dur48h",
}

@lru_cache(maxsize=1)
def sources():
    by_date = {}
    # Keep the snapshot whose epoch is closest to the requested date.
    distances = {}
    for f in sorted((TEAM / "private/startrack").glob("*.tle")):
        try:
            _, first, last = read_tle(f.read_text())
        except (ValueError, OSError):
            continue
        day = (last - timedelta(days=3)).date() + timedelta(days=1)
        stop = (first + timedelta(days=3)).date()
        while day < stop:
            key = day.isoformat()
            distance = abs((day - first.date()).days)
            if key not in distances or distance < distances[key]:
                by_date[key] = {"type": "public", "file": f.name}
                distances[key] = distance
            day += timedelta(days=1)
    for day, name in ARCHIVES.items():
        filename = f"sat_data_{name}.npz"
        if (DATA / "cache" / filename).is_file():
            by_date[day] = {"type": "archive", "file": filename}
    return by_date


HIGHLIGHTS = (
    ("west-lake", "杭州西湖", "西湖", "1789431", ("西湖",)),
    ("qiandao-lake", "千岛湖", "千岛湖", "1789241", ("淳安千岛湖",)),
    ("tai-lake", "太湖", "太湖", "1793666", ("无锡太湖",)),
    ("qinghai-lake", "青海湖", "青海湖", "1797903", ()),
    ("poyang-lake", "鄱阳湖", "鄱阳湖", "1798547", ()),
    ("dongting-lake", "洞庭湖", "洞庭湖", "1812208", ()),
)


@lru_cache(maxsize=1)
def gazetteer():
    return json.loads((TEAM / "startrack/places.json").read_text())


@lru_cache(maxsize=1)
def locations():
    places = {}
    for ident, name, lookup, ref, aliases in HIGHLIGHTS:
        lat, lon, _ = next(row for row in gazetteer()[lookup] if row[2] == ref)
        places[ident] = dict(id=ident, name=name, lat=lat, lon=lon, aliases=aliases, origin="星轨地名库 · GeoNames #" + ref)
    table = json.loads((SKILLS / "sat-orbit/scripts/data/targets.json").read_text())
    for pool in table.values():
        for name, (lat, lon) in pool.items():
            ident = "city-" + name
            places[ident] = dict(id=ident, name=name, lat=lat, lon=lon, aliases=(), origin="星轨 · 本地城市代表点")
    return places


def public_location(place):
    return {k: place[k] for k in ("id", "name", "lat", "lon")}


def catalog():
    dates = sorted(sources())
    return dict(dates=dates, defaultDate="2026-08-05" if "2026-08-05" in dates else next(iter(dates), ""),
                targets=[public_location(locations()[row[0]]) for row in HIGHLIGHTS],
                source="星轨 · 归档星历与公开轨道根数快照", timezone="Asia/Shanghai")


def resolve_other(name):
    key = name.strip().replace("，", ",")
    if re.fullmatch(r"-?\d+(?:\.\d+)?\s*,\s*-?\d+(?:\.\d+)?", key):
        lat, lon = map(float, key.split(","))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("坐标必须是合法的 WGS84 纬度、经度。")
        origin = "用户给定的 WGS84 坐标"
    else:
        hits = gazetteer().get(key, [])
        if not hits:
            for city in locations().values():
                if not city["id"].startswith("city-") or not key.startswith(city["name"]):
                    continue
                short = key[len(city["name"]):].removeprefix("市")
                hits = [row for row in gazetteer().get(short, []) if
                        math.hypot(row[0]-city["lat"], (row[1]-city["lon"])*math.cos(math.radians(city["lat"]))) < .75]
                if hits:
                    break
        if len(hits)>1:
            raise ValueError(f"“{name}”有多个同名地标，请补充城市或给出纬度、经度。")
        if not hits:
            return None
        lat, lon, ref = hits[0]
        origin = "星轨地名库 · GeoNames #" + str(ref)
    ident = "site-" + sha256(f"{name}/{lat}/{lon}".encode()).hexdigest()[:16]
    return dict(id=ident, name=name, lat=lat, lon=lon, aliases=(), origin=origin)


def identify(names):
    result = []
    for name in names:
        if name in locations():
            place = locations()[name]
        else:
            place = next((p for p in locations().values() if name in (p["name"], *p["aliases"])), None)
        if place is None:
            place = resolve_other(name)
        if place is None:
            raise ValueError(f"暂未识别地点“{name}”。请选择观测地点或输入已收录的城市。")
        if place not in result:
            result.append(place)
    if not 1 <= len(result) <= 8:
        raise ValueError("请提供一至八个观测地点。")
    return result


def mentioned(text):
    # Prefer a precise landmark over an overlapping city name, e.g. 杭州西湖.
    hits = []
    for p in locations().values():
        for name in (p["name"], *p["aliases"]):
            start = text.find(name)
            if start >= 0:
                hits.append((start, len(name), p["id"]))
    accepted = []
    for start, size, ident in sorted(hits, key=lambda h: (-h[1], h[0])):
        if not any(start < a + b and a < start + size for a, b, _ in accepted):
            accepted.append((start, size, ident))
    return [i for _, _, i in sorted(accepted)]
