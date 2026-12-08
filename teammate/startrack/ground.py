"""Optional ground data. Never use the language model as a coordinate source."""
import json
import math
import os
import re
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
import requests
from skyfield.api import wgs84
from sources import ZONE


@lru_cache(1)
def gazetteer():
    return json.loads(Path(__file__).with_name("places.json").read_text())


def local_poi(key, cities):
    db = gazetteer()
    hits = db.get(key, [])
    if not hits:
        for city, (lat, lon) in cities.items():
            if key.startswith(city):
                rest = key[len(city):].removeprefix("市")
                hits = [x for x in db.get(rest, []) if math.hypot(x[0]-lat,(x[1]-lon)*math.cos(math.radians(lat))) < .75]
                if hits:
                    break
    if len(hits)>1:
        raise ValueError(f"“{key}”有同名地标。请加城市名称或提供坐标。")
    if hits:
        lat,lon,ref = hits[0]
        return wgs84.latlon(lat,lon), f"GeoNames #{ref} · 地理代表点，请核对"
    return None


def amap(key):
    token=os.environ.get("AMAP_KEY")
    if not token:
        raise ValueError(f"离线库未收录“{key}”，也未配置高德 Web 服务。可换用地标全名或提供 WGS84 纬度,经度。")
    from utils.coordTransform_utils import gcj02_to_wgs84
    try:
        raw=requests.get("https://restapi.amap.com/v5/place/text",params={"key":token,"keywords":key,"page_size":25},timeout=8).json()
        if raw["status"]!="1":
            raise ValueError()
        hits={}
        for p in raw["pois"]:
            name=p["name"].replace(" ","")
            if not name or not key.endswith(name):
                continue
            prefix=key[:-len(name)]
            areas=[p.get(f) or "" for f in ("pname","cityname","adname")]
            variants={""}
            for area in areas:
                variants |= {v+a for v in variants for a in (area,area.rstrip("市省"))}
            if prefix not in variants:
                continue
            lon,lat=map(float,p["location"].split(","))
            if 3<lat<55 and 70<lon<140:
                hits[(lon,lat)]=p["name"]
    except Exception:
        raise ValueError("高德查询失败，请检查服务密钥或改用坐标。") from None
    if len(hits)!=1 or len(raw["pois"])>=25:
        raise ValueError("高德未找到唯一的精确匹配，请补充城市和地标全名，或提供坐标。")
    lon,lat=gcj02_to_wgs84(*next(iter(hits)))
    return wgs84.latlon(lat,lon),"高德 POI · GCJ-02 近似转换为 WGS84"


def environment(site,task):
    lat,lon=map(float,(site.latitude.degrees,site.longitude.degrees))
    params={"latitude":round(lat,5),"longitude":round(lon,5)}
    height=task.get("height",0)
    label="指定高度" if "height" in task else "假设高度"
    if task.get("terrain"):
        try:
            h=requests.get("https://api.open-meteo.com/v1/elevation",params=params,timeout=12).json()["elevation"][0]
            if not -500<=h<=9000: raise ValueError()
            height,label=h,"Open-Meteo GLO-90 地面海拔近似作椭球高"
        except Exception:
            raise ValueError("地形服务未返回有效海拔。请重试，或明确指定高度。") from None
    desc=f"{label} {height:g} 米"
    clouds={}
    if task.get("weather"):
        start=datetime.fromisoformat(task["day"])
        stop=datetime.fromisoformat(task["last"])+timedelta(days=1)
        hours=[(start+timedelta(hours=i)).strftime("%Y-%m-%d %H") for i in range((stop-start).days*24)]
        if task.get("assume_cloud") is not None:
            clouds=dict.fromkeys(hours,task["assume_cloud"])
            desc+=" · 模拟云量（用户假设）"
        elif task.get("weather_service")=="caiyun":
            token=os.environ.get("CAIYUN_TOKEN","")
            if not re.fullmatch("[a-zA-Z0-9_-]{6,100}",token):
                raise ValueError("未配置彩云天气密钥，可改用 Open-Meteo。")
            try:
                url=f"https://api.caiyunapp.com/v2.6/{token}/{lon:.5f},{lat:.5f}/hourly"
                rates=requests.get(url,params={"hourlysteps":72},timeout=12).json()["result"]["hourly"]["cloudrate"]
                clouds={datetime.fromisoformat(r["datetime"]).astimezone(ZONE).strftime("%Y-%m-%d %H"):round(r["value"]*100,2) for r in rates if 0<=r["value"]<=1}
                requested={h for h in hours if task["day"]+" "+task["start"][:2]<=h<=task["last"]+" "+task["finish"][:2]}
                if not requested<=clouds.keys():raise ValueError()
            except Exception:
                raise ValueError("彩云未提供完整的小时预报。请缩短时段或改用 Open-Meteo。") from None
            desc+=" · 彩云小时预报"
        else:
            hist=(datetime.now(ZONE).date()-stop.date()).days>=5
            url="https://archive-api.open-meteo.com/v1/archive" if hist else "https://api.open-meteo.com/v1/forecast"
            params.update(start_date=task["day"],end_date=task["last"],timezone="Asia/Shanghai",hourly="cloud_cover")
            if hist: params["models"]="era5"
            try:
                data=requests.get(url,params=params,timeout=15).json()["hourly"]
                clouds={t.replace("T"," ")[:13]:float(v) for t,v in zip(data["time"],data["cloud_cover"]) if v is not None and 0<=v<=100}
                if not set(hours)<=clouds.keys(): raise ValueError()
            except Exception:
                raise ValueError("该时段的云量资料不完整，未按晴天处理。请重试、取消云量条件或指定模拟云量。") from None
            desc+=" · Open-Meteo "+("ERA5 历史再分析" if hist else "天气模型预报")
    return wgs84.latlon(lat,lon,elevation_m=height),desc,clouds
