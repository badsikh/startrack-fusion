"""Review-only planning; no control or upload interfaces."""
from collections import defaultdict
import math
import random
import numpy as np
import yaml
from skyfield.api import wgs84


def contacts(task, data, sat, public, stations, coords, orbit, fmt):
    times=np.arange(task["begin"],task["end"]+1,20)
    xyz,_=coords(data,sat,times,public)
    result=[]
    for name,station in stations.items():
        lat,lon,h=map(float,station["LLA"])
        site=wgs84.latlon(lat,lon,h)
        angles=orbit._elevations_deg(xyz,site.itrs_xyz.km,lat,lon)
        t=times[angles>=float(station["minimum_elevation_angle"])]
        for g in np.split(t,np.flatnonzero(np.diff(t)>20)+1):
            if len(g)>1:
                result.append((int(g[0]),int(g[-1]),name+" "+fmt(g[0])+" – "+fmt(g[-1]),name))
    return sorted(result)


def enrich(rows,task,config,clouds,link,fmt):
    speed=math.degrees(float(config["satellite_roll"]["roll_velocity"]))
    kept,rejected=[],[]
    for r in rows:
        reasons=[]
        if task.get("weather"):
            r["cloud"]=clouds[r["target"]][r["best"][:13]]
            if r["cloud"] > task.get("cloud",100):
                reasons.append("云量超限")
        if task.get("motion") or task.get("link"):
            sec=r["sec"]
            r["slew"]=math.ceil(r["angle"]/speed)
            a,b=sec-r["slew"],sec+r["slew"]
            r.update(prepare=fmt(a),reset=fmt(b))
            if "warmup" in task or "cooldown" in task:
                on=sec-task.get("warmup",0)
                off=sec+task.get("cooldown",0)
                r.update(cameraOn=fmt(on),cameraOff=fmt(off))
                a,b=min(a,on),max(b,off)
            r.update(occupiedStart=a,occupiedEnd=b)
            if a<task["begin"] or b>task["end"]:
                reasons.append("准备或复位超出查询时段")
            if task.get("link"):
                passes=link[r["sat"]]
                before=[p for p in passes if p[1]<=a]
                after=[p for p in passes if p[0]>=b]
                if before and after:
                    r.update(up=before[-1][2],down=after[0][2],
                             slots=[[x[0],x[1],x[3]] for x in (before[-1],after[0])])
                else:
                    reasons.append("时段内缺少完整的拍前或拍后通信机会")
        if reasons:
            r["why"]="、".join(reasons)
            rejected.append(r)
        else:
            kept.append(r)
    return kept,rejected,speed


def genetic(rows, constraints, repeat):
    """Adapt original crossover/mutation to candidate-index encoding, local CPU only."""
    from satellite_plan_GA import GeneticAlgorithm
    from deap import algorithms, base, creator, tools

    groups=defaultdict(list)
    for i,r in enumerate(rows):
        groups[i if repeat else r["target"]].append(i)
    if len(groups)>200:
        raise ValueError("遗传算法候选过多，请缩短时段或使用默认整数规划。")
    conflicts=[set() for _ in rows]
    for group in constraints:
        for i in group: conflicts[i].update(group)
    class Search(GeneticAlgorithm):
        def __init__(self):
            self.tasks=groups
        def create_gene(self,k):
            return random.choice([-1]+groups[k])
    search=Search()
    def decode(genes):
        chosen=set()
        for i in genes:
            if i>=0 and not chosen.intersection(conflicts[i]):chosen.add(i)
        return sorted(chosen)
    def score(ind):
        chosen=decode(ind)
        return len(chosen),-sum(rows[i]["angle"] for i in chosen)
    np.random.seed(42)
    random.seed(42)
    creator.create("Score",base.Fitness,weights=(1.,1.))
    creator.create("Genome",list,fitness=creator.Score)
    box=base.Toolbox()
    box.register("evaluate",score)
    box.register("mate",search.crossover)
    box.register("mutate",search.mutation)
    box.register("select",tools.selTournament,tournsize=3)
    pop=[creator.Genome([search.create_gene(k) for k in groups]) for _ in range(96)]
    best=tools.HallOfFame(1)
    algorithms.eaSimple(pop,box,.7,.35,40,halloffame=best,verbose=False)
    return decode(best[0])


def link_conflict(a,b):
    # Fixed nearest pre/post contacts. Same satellite can batch multiple tasks.
    if a["sat"]==b["sat"]:
        return any(u<=y["occupiedEnd"] and v>=y["occupiedStart"]
                   for x,y in ((a,b),(b,a)) for u,v,_ in x["slots"])
    return any(st==st2 and u<=v2 and u2<=v
               for u,v,st in a["slots"] for u2,v2,st2 in b["slots"])
