"""Versioned task drafts and local simulated receipts. No external transport."""
import hashlib
import json
from datetime import datetime, timezone
from .sources import ZONE

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()

def utc(value):
    return datetime.strptime(value,"%Y-%m-%d %H:%M:%S").replace(tzinfo=ZONE).astimezone(timezone.utc).isoformat()

def draft(item):
    task,result=item.get("task",{}),item.get("result",{})
    rows=result.get("rows",[])
    if item["status"]!="done" or task.get("mode")!="plan" or not result.get("selected"):
        raise ValueError("请先完成一次有推荐结果的成像排程。")
    selected=[rows[i] for i in result["selected"]]
    points={n:(lat,lon) for n,lat,lon in result["points"]}
    items=[]
    for i,r in enumerate(selected):
        lat,lon=points[r["target"]]
        task_id=f"ST-{item['id']}-{i+1}"
        height=result.get("heights",{}).get(r["target"])
        # Legacy snapshots did not persist height; do not invent it.
        actions=[dict(action="earth-observation",sat_id=r["sat"],triggerTime=utc(r["best"]),lat=lat,lon=lon)]
        for field,action in (("prepare","attitude-adjust"),("cameraOn","camera-power-on"),("cameraOff","camera-power-off"),("reset","attitude-reset")):
            if r.get(field):
                a=dict(action=action,sat_id=r["sat"],triggerTime=utc(r[field]))
                if field=="prepare":
                    a.update(offNadirAngle=r["angle"],targetRoll=None)
                actions.append(a)
        actions.sort(key=lambda a:a["triggerTime"])
        items.append(dict(task_type="earth_observation",task_version=1,task_id=task_id,
                          observation_mode="continuous" if task.get("repeat") else "single",
                          location_type="point",location=r["target"],LLA=[lat,lon,height],
                          sat_id=r["sat"],time_constraints=dict(task_start=utc(r["start"]),task_end=utc(r["end"])),
                          recommended_time=utc(r["best"]),payload=None,
                          cloud_cover_percent=r.get("cloud"),off_nadir_degrees=r["angle"],
                          actions=actions))
    constraints={k:task[k] for k in ("angle","sun","gap","cloud","weather","terrain","height","assume_cloud","motion","link","repeat","warmup","cooldown","exclude","sats","ga") if k in task}
    packet=dict(schema_version="startrack-task/1",mode="simulation",source_turn=item["id"],
                timezone="UTC",coordinate_system="WGS84",height_unit="m",
                uplink_packet={"data":{"task_list":items,"planning_constraints":constraints}},
                provenance=dict(orbit=task["source"],locations=result.get("pointSources",{})),
                unresolved=["载荷型号及工作模式","星上可用状态","任务优先级和实际资源占用","正式指令协议与签名","完整姿态控制参数"])
    return dict(revision=digest(packet),packet=packet,
                summary=dict(count=len(items),targets=list(points),source_type=task["source"]["type"]),
                transport=dict(mode="simulation",available=True,live_available=False,
                    message="仅提交到本机模拟接收端，模拟回执不代表卫星已接收或执行。"))

def receive(packet, scenario):
    """Validate a generated task envelope, then produce a labeled deterministic receipt."""
    try:
        data=packet["uplink_packet"]["data"]["task_list"]
        assert packet["mode"]=="simulation" and packet["timezone"]=="UTC" and data
        for r in data:
            assert r["task_type"]=="earth_observation" and r["sat_id"].startswith("SCS-01-")
            assert len(r["LLA"])==3 and -90<=r["LLA"][0]<=90 and -180<=r["LLA"][1]<=180
            assert r["time_constraints"]["task_start"]<=r["recommended_time"]<=r["time_constraints"]["task_end"]
    except (KeyError,TypeError,AssertionError):
        return "rejected","INVALID_TASK","模拟接收端拒绝了任务，数据校验未通过。",[]
    if scenario=="reject":
        return "rejected","SIM_RESOURCE_BUSY","模拟接收端拒绝了任务，指定卫星资源已被占用。",[]
    if scenario=="timeout":
        return "timeout","SIM_NO_ACK","模拟超时，未收到回执，接收状态未知。",[]
    return "accepted","SIM_ACCEPTED","本机模拟接收端已接收并校验任务。",[
        dict(task_id=r["task_id"],sat_id=r["sat_id"],accepted=True,
             response=f"Updated tasks for satellite {r['sat_id']}") for r in data]

