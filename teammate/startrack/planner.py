"""Bounded, read-only numerical worker. Input and progress use JSON lines."""

import json
import os
import yaml
from ground import local_poi, amap, environment
from scheduling import genetic, contacts, enrich, link_conflict
from datetime import datetime
from pathlib import Path
import sys

import numpy as np
from scipy.interpolate import CubicHermiteSpline
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import csr_matrix
from skyfield.api import EarthSatellite, load_file, wgs84
from skyfield.framelib import itrs

from sources import read_tle, ZONE

scripts = (
    Path(os.environ["QWENPAW_WORKING_DIR"])
    / "workspaces/guihua/skills/sat-planning/scripts"
)
sys.path.insert(0, str(scripts))
from archive_plan import DATA, DAYS, IMAGING, orbit, site_for


def locate(name, landmarks):
    key = name.strip().replace("，", ",")
    if "," in key:
        try:
            return site_for(key), "用户提供的坐标"
        except ValueError:
            raise ValueError("坐标格式应为纬度,经度。纬度范围为 ±90°，经度为 ±180°。")
    compact = "".join(key.split())
    hits = [p for p in landmarks if any(
        compact == area + alias for area in ["", *p["areas"]] for alias in p["names"]
    )]
    if len(hits) > 1:
        raise ValueError(f"“{name}”有多个同名地标，请补充城市或提供纬度,经度。")
    if hits:
        hit = hits[0]
        return wgs84.latlon(hit["lat"], hit["lon"]), hit["source"]
    try:
        return site_for(key), "本地地名库代表点"
    except ValueError as exc:
        if "未收录" not in str(exc): raise
    cities=json.loads(orbit.TARGETS_FILE.read_text())["domestic"]
    return local_poi(compact,cities) or amap(compact)


def emit(**payload):
    print(json.dumps(payload, ensure_ascii=False, allow_nan=False), flush=True)


def fmt(sec):
    return datetime.fromtimestamp(int(sec), ZONE).strftime("%Y-%m-%d %H:%M:%S")


def coords(data, sat, times, public):
    if public:
        g = data[sat].at(orbit._skyfield_times_from_ms(times * 1000))
        if any(g.message):
            raise ValueError("轨道传播失败，请改选日期。")
        pos = g.frame_xyz(itrs).km.T
        loc = wgs84.subpoint(g)
        lla = np.column_stack(
            (loc.latitude.degrees, loc.longitude.degrees, loc.elevation.km)
        )
    else:
        curve = data[sat]
        rows = np.column_stack((times * 1000, curve(times), curve(times, 1)))
        ecef, loc = orbit._j2000_to_ecef_and_subpoint(rows)
        pos, lla = ecef[:, 1:4], loc[:, 1:]
    if not np.isfinite(pos).all() or not np.all((lla[:, 2] > 300) & (lla[:, 2] < 650)):
        raise ValueError("星历覆盖不足或轨道高度超出本系统适用范围。")
    return pos, lla


def find_windows(data, sat, sites, task, public, planets):
    start, end = task["begin"], task["end"]
    coarse = np.unique(np.r_[np.arange(start, end + 1, 60), end])
    xyz, _ = coords(data, sat, coarse, public)
    # 30° at 650 km has <800 km slant range; nearest sample adds <=30 s of motion.
    for name, site in sites.items():
        target = site.itrs_xyz.km
        near = coarse[np.linalg.norm(xyz - target, axis=1) < 1150]
        times = np.unique(near[:, None] + np.arange(-32, 33))
        times = times[(times >= start) & (times <= end)]
        if not times.size:
            continue
        pos, lla = coords(data, sat, times, public)
        lat, lon = np.deg2rad(lla[:, :2]).T
        normal = np.column_stack(
            (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
        )
        ray = pos - target
        dot = np.sum(normal * ray, axis=1) / np.linalg.norm(ray, axis=1)
        angles = np.rad2deg(np.arccos(np.clip(dot, -1, 1)))
        idx = np.flatnonzero(angles <= task["angle"])
        if not len(idx):
            continue
        times, angles = times[idx], angles[idx]
        sun = (
            (planets["earth"] + site)
            .at(orbit._skyfield_times_from_ms(times * 1000))
            .observe(planets["sun"])
            .apparent()
            .altaz()[0]
            .degrees
        )
        eligible = np.flatnonzero(sun >= task["sun"])
        for group in np.split(
            eligible, np.flatnonzero(np.diff(times[eligible]) != 1) + 1
        ):
            if not len(group):
                continue
            best = group[np.argmin(angles[group])]
            yield dict(
                target=name,
                sat=sat,
                start=fmt(times[group[0]]),
                end=fmt(times[group[-1]]),
                best=fmt(times[best]),
                sec=int(times[best]),
                angle=round(float(angles[best]), 4),
                sun=round(float(sun[best]), 4),
            )


def choose(rows, gap, repeat=False, ga=False):
    """At most one instantaneous observation per target; conflict cliques by satellite."""
    if not rows:
        return []
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(r["target"], []).append(i)
    constraints = [[i] for i in range(len(rows))] if repeat else list(groups.values())
    bysat = {}
    for i, r in enumerate(rows):
        bysat.setdefault(r["sat"], []).append(i)
    for indices in bysat.values():
        indices.sort(key=lambda i: rows[i]["sec"])
        j = 0
        for k, i in enumerate(indices):
            while j < len(indices) and rows[indices[j]]["sec"] - rows[i]["sec"] < gap:
                j += 1
            if j > k + 1:
                constraints.append(indices[k:j])
            if rows[i].get("slew") is not None:
                for other in indices[j:]:
                    if rows[other]["occupiedStart"] < rows[i]["occupiedEnd"]:
                        constraints.append([i,other])
    if "slots" in rows[0]:
        constraints.extend([i,j] for i,a in enumerate(rows)
                           for j in range(i) if link_conflict(a,rows[j]))
    if ga:
        emit(step="遗传算法搜索排程")
        return genetic(rows,constraints,repeat)
    rr, cc = zip(*[(n, i) for n, group in enumerate(constraints) for i in group])
    matrix = csr_matrix(
        (np.ones(len(rr)), (rr, cc)), shape=(len(constraints), len(rows))
    )
    # Reward for any extra target exceeds the largest possible total angular cost.
    cost = [r["angle"] - (31 * (len(rows) if repeat else len(groups))) for r in rows]
    result = milp(
        cost,
        integrality=np.ones(len(rows)),
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(matrix, 0, 1),
        options={"time_limit": 15, "mip_rel_gap": 0},
    )
    if not result.success:
        raise ValueError("未能完成排程优化，请减少目标后重试。")
    return [i for i, x in enumerate(result.x) if x > 0.5]


def load_records(task, sats):
    src = task["source"]
    if src["type"] == "public":
        folder = Path(os.environ["QWENPAW_SECRET_DIR"]) / "startrack"
        pairs, _, _ = read_tle((folder / src["file"]).read_text())
        return {
            sat: EarthSatellite(*pairs[str(orbit.SATELLITES[sat])], sat, orbit.TS)
            for sat in sats
        }
    lookup = {}
    with np.load(DATA / "cache" / src["file"], allow_pickle=False) as z:
        for sat in sats:
            a = z[sat]
            epochs = a[:, 0] / 1000
            if not np.all(np.diff(epochs) == 10):
                raise ValueError("归档采样不连续。")
            lookup[sat] = CubicHermiteSpline(
                epochs, a[:, 1:4], a[:, 4:7], extrapolate=False
            )
    return lookup


def main(task):
    mode = task["mode"]
    if mode == "metadata":
        return {
            "archives": {
                date: "sat_data_" + f + ".npz"
                for date, f in DAYS.items()
                if (DATA / "cache" / ("sat_data_" + f + ".npz")).is_file()
            }
        }
    if mode == "members":
        emit(step="读取星座清单")
        return {
            "rows": [
                dict(sat=k, id=v, role="成像星" if k in IMAGING else "计算星")
                for k, v in orbit.SATELLITES.items()
            ]
        }
    imaging = mode not in ("position","track","scene")
    sats = task["sats"] or (IMAGING if imaging else sorted(orbit.SATELLITES))
    sats=[s for s in sats if s not in task.get("exclude",[])]
    if not sats: raise ValueError("全部卫星均被排除，请调整限制。")
    if imaging and mode!="ground" and any(k not in IMAGING for k in sats):
        raise ValueError("01 和 02 是计算星。请选 03–12 号成像星，或取消卫星限制。")
    sites, labels, clouds = {}, {}, {}
    if imaging:
        emit(step="定位观测目标")
        landmarks = json.loads(Path(__file__).with_name("landmarks.json").read_text())
        names=task["targets"]
        if mode=="discover" and not names:
            if len(sats)!=1: raise ValueError("请指定一颗成像星用于筛选候选城市。")
            if task.get("terrain") or task.get("weather"):
                raise ValueError("城市池初筛仅使用轨道和光照。请指定最多 8 个地点再加入环境条件。")
            names=list(json.loads(orbit.TARGETS_FILE.read_text())[task.get("pool","domestic")])
        for name in names:
            sites[name], labels[name] = locate(name, landmarks)
        if task.get("weather") or task.get("terrain"):
            emit(step="核对地面环境数据")
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=3) as pool:
            for name,(site,note,weather) in zip(names,pool.map(lambda x:environment(x,task),list(sites.values()))):
                sites[name]=site
                labels[name]+=" · "+note
                clouds[name]=weather
        if mode=="ground":
            return {"rows":[dict(target=n,lat=float(v.latitude.degrees),lon=float(v.longitude.degrees),
                             label=labels[n],hour=h,cloud=c) for n,v in sites.items()
                             for h,c in (clouds[n] or {"":None}).items()
                             if not h or fmt(task["begin"])[:13]<=h<=fmt(task["end"])[:13]]}
    public = task["source"]["type"] == "public"
    emit(step="读取公开轨道根数" if public else "读取归档星历")
    data = load_records(task, sats)
    rows = []
    if mode=="scene":
        emit(step="生成运动轨迹")
        step=max(20,int(np.ceil((task["end"]-task["begin"])/1800)))
        times=np.unique(np.r_[np.arange(task["begin"],task["end"]+1,step),task["end"],task.get("events",[])])
        times=times[(times>=task["begin"])&(times<=task["end"])]
        tracks={}
        for sat in sats:
            _,lla=coords(data,sat,times,public)
            tracks[sat]=np.round(lla,6).tolist()
        result=dict(times=times.astype(int).tolist(),tracks=tracks,step=step)
        if task.get("closed_display"):
            if public:raise ValueError("闭合展示只使用原包状态。")
            from skyfield.keplerlib import propagate
            from sgp4.earth_gravity import wgs84 as earth_gravity
            mu=earth_gravity.mu
            display_tracks,periods={},{}
            for sat in sats:
                # Original archive is J2000 m and m/s; propagate in km and s.
                position=data[sat](task["begin"])/1000
                velocity=data[sat](task["begin"],1)/1000
                energy=np.dot(velocity,velocity)/2-mu/np.linalg.norm(position)
                if not np.isfinite(energy) or energy>=0:raise ValueError("原包状态不是可闭合椭圆轨道。")
                semimajor=-mu/(2*energy)
                period=2*np.pi*np.sqrt(semimajor**3/mu)
                if not 4800<period<7200:raise ValueError("原包轨道周期超出展示范围。")
                offset=np.linspace(0,period,361)
                pos,vel=propagate(position,velocity,0.,offset,mu)
                if np.linalg.norm(pos[:,-1]-pos[:,0])>1e-5:raise ValueError("轨道环闭合检查失败。")
                # Fixed epoch orientation: an osculating orbit diagram, not an Earth-fixed history.
                rows=np.column_stack((np.full(len(offset),task["begin"]*1000),pos.T*1000,vel.T*1000))
                _,loc=orbit._j2000_to_ecef_and_subpoint(rows)
                if not np.isfinite(loc).all():raise ValueError("轨道环包含无效坐标。")
                points=np.round(loc[:,1:],6);points[-1]=points[0]
                display_tracks[sat]=points.tolist();periods[sat]=float(period)
            result.update(display_tracks=display_tracks,periods=periods,display_kind="archive-state-two-body-closed-orbits",display_note="原包状态推导的闭合轨道示意；固定地球朝向，不用于任务计算。")
        return result
    if mode=="track":
        emit(step="采样卫星轨迹")
        times=np.unique(np.r_[np.arange(task["begin"],task["end"]+1,task.get("step",60)),task["end"]])
        if len(times)*len(sats)>5000: raise ValueError("轨迹超过 5000 点，请增大采样间隔或缩短时间。")
        for sat in sats:
            pos,lla=coords(data,sat,times,public)
            for sec,(lat,lon,h),v in zip(times,lla,pos):
                rows.append(dict(sat=sat,time=fmt(sec),lat=lat,lon=lon,alt=h,xyz=[round(x,4) for x in v]))
        return {"rows":rows}
    if not imaging:
        emit(step="计算星下点")
        for sat in sats:
            _, lla = coords(data, sat, np.array([task["begin"]]), public)
            lat, lon, alt = map(float, lla[0])
            rows.append(
                dict(sat=sat, lat=round(lat, 4), lon=round(lon, 4), alt=round(alt, 2))
            )
        return {"rows": rows}
    planets = load_file(str(DATA / "de421.bsp"))
    for n, sat in enumerate(sats, 1):
        emit(step="计算过境与光照", detail=f"{n}/{len(sats)} · {sat}")
        rows.extend(find_windows(data, sat, sites, task, public, planets))
    rows.sort(key=lambda row: (row["sec"], row["sat"]))
    config=yaml.safe_load((scripts/"config/satellite_config_base.yaml").read_text())
    links={}
    if task.get("link"):
        emit(step="估算地面站通信机会")
        for sat in set(r["sat"] for r in rows):
            links[sat]=contacts(task,data,sat,public,config["ground_station"],coords,orbit,fmt)
    rows,rejected,speed=enrich(rows,task,config,clouds,links,fmt)
    emit(step="校验窗口与同星间隔" if mode == "plan" else "汇总候选窗口")
    return {
        "rows": rows,
        "rejected":rejected,"speed":speed, "poolCount":len(sites),
        "selected": choose(rows, task["gap"],task.get("repeat"),task.get("ga")) if mode == "plan" else [],
        "heights":{n:float(v.elevation.m) for n,v in sites.items()},
        "pointSources": labels,
        "points": [
            [n, float(site.latitude.degrees), float(site.longitude.degrees)]
            for n, site in sites.items() if mode!="discover" or any(r["target"]==n for r in rows)
        ],
        "satCount": len(sats),
    }


if __name__ == "__main__":
    try:
        emit(result=main(json.load(sys.stdin)))
    except ValueError as error:
        emit(error=str(error))
