"""Subprocess adapter around the unmodified teammate worker and simulation format."""
from contextlib import redirect_stdout
from datetime import datetime
import json
import os
from pathlib import Path
import sys

from catalog import TEAM
from startrack import missions
from startrack.sources import ZONE

os.environ["QWENPAW_WORKING_DIR"] = str(TEAM / "state")
os.environ["QWENPAW_SECRET_DIR"] = str(TEAM / "private")
sys.path.insert(0, str(TEAM / "startrack"))
import planner
import numpy as np


def local_time(seconds):
    return datetime.fromtimestamp(float(seconds), ZONE).isoformat(timespec="seconds")


def run(request):
    task, targets = request["task"], request["targets"]
    points = {f'{p["lat"]:.6f},{p["lon"]:.6f}': p for p in targets}
    task["targets"] = list(points)
    result = planner.main(task)
    for record in result["rows"]:
        record["target"] = points[record["target"]]["name"]
    result["points"] = [[points[key]["name"], lat, lon] for key, lat, lon in result["points"]]
    result["heights"] = {points[key]["name"]: value for key, value in result["heights"].items()}
    result["pointSources"] = request["labels"]
    ids = {p["name"]:p["id"] for p in targets}
    windows = []
    selected = set(result["selected"])
    if result["rows"]:
        sats = sorted({row["sat"] for row in result["rows"]})
        records = planner.load_records(task, sats)
        for i, row in enumerate(result["rows"]):
            sec = row["sec"]
            times = np.unique(np.r_[np.arange(max(task["begin"], sec - 300), min(task["end"], sec + 300) + 1, 20), sec])
            _, positions = planner.coords(records, row["sat"], times, task["source"]["type"] == "public")
            track = [{"time": local_time(t), "lat": round(float(lat),6), "lon": round(float(lon),6),
                      "altKm": round(float(height),4)} for t,(lat,lon,height) in zip(times, positions)]
            key = f'{row["sat"]}-{sec}-{ids[row["target"]]}'
            windows.append(dict(id=key,targetId=ids[row["target"]],targetName=row["target"],satellite=row["sat"],
                                start=row["start"].replace(" ","T")+"+08:00",end=row["end"].replace(" ","T")+"+08:00",
                                best=local_time(sec),angle=row["angle"],sun=row["sun"],selected=i in selected,track=track))
    task["targets"] = [p["name"] for p in targets]
    item = dict(id=missions.digest(task)[:16], status="done", task=task, result=result)
    mission = missions.draft(item) if selected else None
    return dict(date=task["day"], source=("星轨 · 归档轨道星历" if task["source"]["type"]=="archive" else "星轨 · 公开 TLE 历史快照"),
                targets=targets, windows=windows, timezone="Asia/Shanghai", mission=mission,
                constraints={k:task[k] for k in ("angle","sun","gap","sats")})


if __name__ == "__main__":
    try:
        with redirect_stdout(sys.stderr):
            output = run(json.load(sys.stdin))
        print(json.dumps(output,ensure_ascii=False,allow_nan=False))
    except ValueError as exc:
        print(json.dumps({"error":str(exc)},ensure_ascii=False))
