"""Authenticated QwenPaw planning routes and durable turn state."""

import asyncio
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import time
from uuid import UUID
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from qwenpaw.constant import SECRET_DIR, WORKING_DIR
from .intent import Edit, interpret, task_from
from .professional import sources as professional_sources
from .sources import public_source

router = APIRouter()
folder = Path(SECRET_DIR) / "startrack"
worker = Path(__file__).resolve().with_name("planner.py")
jobs = {}
archives = None
log = logging.getLogger(__name__)


@contextmanager
def db():
    con = sqlite3.connect(folder / "tasks.sqlite")
    try:
        with con:
            yield con
    finally:
        con.close()


def owner(request: Request, response: Response):
    name = getattr(request.state, "user", None)
    if not name:
        raise HTTPException(401, "请登录星轨。")
    response.headers["Cache-Control"] = "no-store"
    return name


def turns(user, sid):
    with db() as con:
        return [
            json.loads(row[0])
            for row in con.execute(
                "SELECT value FROM turns WHERE owner=? AND sid=? ORDER BY seq",
                (user, str(sid)),
            )
        ]


def save(item):
    with db() as con:
        con.execute(
            "UPDATE turns SET value=? WHERE id=?",
            (json.dumps(item, ensure_ascii=False), item["id"]),
        )


async def compute(task, on_step):
    env = {
        "PATH": os.defpath,
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "QWENPAW_WORKING_DIR": str(WORKING_DIR),
        "QWENPAW_SECRET_DIR": str(SECRET_DIR),
    }
    for name in ("AMAP_KEY","CAIYUN_TOKEN"):
        if os.environ.get(name):env[name]=os.environ[name]
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(worker),
        env=env,
        limit=2**22,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        proc.stdin.write(json.dumps(task).encode())
        await proc.stdin.drain()
        proc.stdin.close()
        result = None
        async for line in proc.stdout:
            event = json.loads(line)
            if "step" in event:
                on_step(event["step"], event.get("detail", ""))
            if "error" in event:
                raise ValueError(event["error"])
            if "result" in event:
                result = event["result"]
        if await proc.wait() != 0 or result is None:
            raise RuntimeError("worker failure")
        return result
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


async def coverage():
    global archives
    if archives is None:
        meta = await asyncio.wait_for(
            compute({"mode": "metadata"}, lambda *args: None), 20
        )
        archives = meta["archives"]
    return {"public": await public_source(folder), "archives": archives}


@router.get("/coverage")
async def get_coverage(user=Depends(owner)):
    return await coverage()


async def run(item, history, action):
    def progress(label, detail=""):
        steps = item["steps"]
        if not steps or steps[-1]["label"] != label:
            steps.append({"label": label, "at": time.time()})
        steps[-1]["detail"] = detail
        save(item)

    try:
        async with asyncio.timeout(300):
            if item.get("agent", "guihua") != "guihua":
                from .fusion import dispatch
                if await dispatch(item, history, progress):
                    item["status"] = "done"
                    return
            progress("检查轨道数据")
            info = await coverage()
            prior = next(
                (
                    x["task"]
                    for x in reversed(history)
                    if x.get("status") == "done" and x.get("task", {}).get("day")
                ),
                {},
            )
            if action == "plan" and prior.get("mode") == "windows":
                progress("沿用上一轮条件")
                edit = Edit(mode="plan",repeat=False)
            else:
                progress("理解问题与上下文")
                edit = await interpret(
                    item["question"],
                    history,
                    prior,
                    {
                        "public": info["public"]["days"],
                        "archive": list(info["archives"]),
                    },
                )
            if edit.mode == "reply":
                if not edit.answer.strip():
                    raise ValueError("请补充地点、时间或具体任务。")
                item["result"] = {"text": edit.answer}
            else:
                progress("校验任务条件")
                try:
                    task = task_from(edit, prior, **info)
                except ValueError as exc:
                    item.update(status="done", result={"text": str(exc)})
                    return
                item["professional_sources"]=item.get("professional_sources",[])+professional_sources(["guihua"])
                item["task"] = task
                item["result"] = await compute(task, progress)
            item["status"] = "done"
    except asyncio.CancelledError:
        item.update(status="stopped", error="已停止本次任务。")
    except TimeoutError:
        item.update(
            status="failed", error="任务超过 5 分钟。请缩短时段或减少目标后重试。"
        )
    except ValueError as exc:
        item.update(status="failed", error=str(exc)[:200])
    except Exception as exc:
        log.warning("Planning job %s failed: %s", item["id"], type(exc).__name__)
        item.update(status="failed", error="任务未完成，请检查模型连接和数据后重试。")
    finally:
        item["finished"] = time.time()
        save(item)
        jobs.pop(item["id"], None)


class Question(BaseModel):
    id: UUID
    question: str = Field(min_length=1, max_length=1400)
    parent: UUID | None = None
    action: Literal["ask", "plan"] = "ask"
    agent: Literal["auto", "guihua", "yingzheng", "gande", "gande_v2", "taiyi", "lisi"] = "guihua"
    data_source: str = Field("archive", pattern=r"^(archive|synthetic|upload:[0-9a-f-]{36})$")
    scenario: Literal["baseline", "anomaly"] = "anomaly"
    sim_asset: Literal["TS-1", "TS-2", "TS-3", "TX-1", "TX-2", "YG-1"] = "TS-1"


@router.get("/conversations")
async def conversations(user=Depends(owner)):
    with db() as con:
        rows = con.execute(
            """
        SELECT a.sid, json_extract(a.value,'$.question'),json_extract(b.value,'$.created')
        FROM (SELECT MIN(seq) lo, MAX(seq) hi FROM turns WHERE owner=? GROUP BY sid) t
        JOIN turns a ON a.seq=t.lo JOIN turns b ON b.seq=t.hi ORDER BY t.hi DESC""",
            (user,),
        )
        return [
            {"sid": sid, "title": title[:90], "time": ts} for sid, title, ts in rows
        ]


@router.get("/conversations/{sid}")
async def conversation(sid: UUID, user=Depends(owner)):
    return turns(user, sid)


@router.delete("/conversations/{sid}")
async def remove(sid: UUID, user=Depends(owner)):
    history = turns(user, sid)
    if history and history[-1]["status"] == "running":
        raise HTTPException(409, "请先停止正在处理的任务。")
    for x in history:
        with db() as con:
            pending=con.execute("SELECT 1 FROM submissions WHERE turn=? AND owner=? AND json_extract(value,'$.status') IN ('submitted','validating')",(x["id"],user)).fetchone()
        if pending:raise HTTPException(409,"请等待模拟提交返回结果后再删除。")
    with db() as con:
        con.execute("DELETE FROM sim_receipts WHERE owner=? AND turn IN (SELECT id FROM turns WHERE owner=? AND sid=?)", (user,user,str(sid)))
        for table in ("scenes","submissions"):
            field="id" if table=="scenes" else "turn"
            con.execute(f"DELETE FROM {table} WHERE owner=? AND {field} IN (SELECT id FROM turns WHERE owner=? AND sid=?)",(user,user,str(sid)))
        con.execute("DELETE FROM turns WHERE owner=? AND sid=?", (user, str(sid)))
    import shutil
    for item in history:
        shutil.rmtree(Path(SECRET_DIR)/"startrack/reports"/item["id"], ignore_errors=True)
    return {"deleted": True}


@router.post("/conversations/{sid}", status_code=202)
async def submit(sid: UUID, payload: Question, user=Depends(owner)):
    history = turns(user, sid)
    key = str(payload.id)
    for existing in history:
        if existing["id"] == key:
            return existing
    if history and history[-1]["status"] == "running":
        raise HTTPException(409, "该对话仍有任务正在执行。")
    if (history[-1]["id"] if history else "") != (
        str(payload.parent) if payload.parent else ""
    ):
        raise HTTPException(409, "对话已更新，请检查最近一条结果再发送。")
    if len(jobs) >= 3:
        raise HTTPException(429, "已有三个任务正在处理，请稍后再试。")
    if not payload.question.strip():
        raise HTTPException(422, "请输入任务。")
    item = {
        "id": key,
        "created": time.time(),
        "owner": user,
        "agent": payload.agent,
        "data_source": payload.data_source,
        "scenario": payload.scenario,
        "sim_asset": payload.sim_asset,
        "question": payload.question.strip(),
        "status": "running",
        "steps": [],
    }
    with db() as con:
        try:
            con.execute(
                "INSERT INTO turns(owner,sid,id,value) VALUES(?,?,?,?)",
                (user, str(sid), key, json.dumps(item, ensure_ascii=False)),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(409, "请求编号重复。")
    jobs[key] = asyncio.create_task(run(item, history, payload.action))
    return item


def current(user, key):
    with db() as con:
        row = con.execute(
            "SELECT value FROM turns WHERE owner=? AND id=?", (user, str(key))
        ).fetchone()
    if not row:
        raise HTTPException(404, "该任务已删除。")
    return json.loads(row[0])


@router.get("/turns/{key}")
async def poll(key: UUID, user=Depends(owner)):
    return current(user, key)


@router.post("/turns/{key}/stop")
async def stop(key: UUID, user=Depends(owner)):
    current(user, key)
    job = jobs.get(str(key))
    if job:
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
    return current(user, key)


scene_semaphore = asyncio.Semaphore(2)
scene_jobs = {}
delivery_jobs = {}

def owned_record(con, table, user, key):
    row=con.execute(f"SELECT value FROM {table} WHERE owner=? AND id=?", (user,str(key))).fetchone()
    return json.loads(row[0]) if row else None

overview_lock = asyncio.Lock()
overview_scene = None

@router.get("/constellation-scene")
async def constellation_scene(user=Depends(owner)):
    """Local archived SCS constellation; no fabricated elements or model call."""
    global overview_scene
    async with overview_lock:
        if overview_scene is None:
            meta = await asyncio.wait_for(compute({"mode":"metadata"},lambda *a:None),20)
            available = meta["archives"]
            if not available:raise HTTPException(409,"原包中没有可用的归档轨道数据。")
            day = max(available)
            task = task_from(Edit(mode="track",day=day,start="12:00:00",finish="14:00:00"),{},public={"days":[]},archives=available)
            task.update(mode="scene",closed_display=True,sats=[f"SCS-01-{i:02}" for i in range(1,13)])
            result = await asyncio.wait_for(compute(task,lambda *a:None),70)
            result.update(begin=task["begin"],end=task["end"],day=day,source=task["source"])
            overview_scene = result
        return overview_scene

@router.get("/turns/{key}/scene")
async def scene(key: UUID, user=Depends(owner)):
    item=current(user,key)
    task=item.get("task",{})
    if item["status"]!="done" or task.get("mode") not in ("plan","windows","position","track","discover"):
        raise HTTPException(409,"这条结果没有可展示的轨道。")
    with db() as con:
        existing=owned_record(con,"scenes",user,key)
    if existing:return existing
    async def build():
        async with scene_semaphore:
            original=task.get("mode")
            selected=task.get("sats") or (
                [f"SCS-01-{i:02}" for i in range(1 if original in ("track","position") else 3,13)])
            satids=[s for s in selected if s not in task.get("exclude",[])]
            events=[]
            for row in item.get("result",{}).get("rows",[]):
                if "sec" in row:events.append(row["sec"])
            result=await asyncio.wait_for(compute(dict(task,mode="scene",sats=satids,events=events),lambda *a:None),70)
            result.update(begin=task["begin"],end=task["end"],source=task["source"])
            # Deletion during calculation must not recreate orphaned data.
            current(user,key)
            with db() as con:
                con.execute("INSERT OR REPLACE INTO scenes(owner,id,value) VALUES(?,?,?)",
                    (user,str(key),json.dumps(result,ensure_ascii=False)))
            return result
    jobkey=(user,str(key))
    if jobkey not in scene_jobs:
        if len(scene_jobs)>=4:raise HTTPException(429,"轨迹计算繁忙，请稍后重试。")
        scene_jobs[jobkey]=asyncio.create_task(build())
        scene_jobs[jobkey].add_done_callback(lambda job:scene_jobs.pop(jobkey,None))
    try:return await asyncio.shield(scene_jobs[jobkey])
    except (TimeoutError,ValueError):
        raise HTTPException(503,"轨迹生成失败，请缩短查询时间后重试。")

@router.get("/turns/{key}/mission")
async def mission(key: UUID, user=Depends(owner)):
    from .missions import draft
    try:review=draft(current(user,key))
    except ValueError as e:raise HTTPException(409,str(e))
    with db() as con:
        row=con.execute("SELECT sid FROM turns WHERE owner=? AND id=?",(user,str(key))).fetchone()
        latest=con.execute("""SELECT id FROM turns WHERE owner=? AND sid=? AND
            json_extract(value,'$.task.mode')='plan' AND json_extract(value,'$.status')='done'
            ORDER BY seq DESC LIMIT 1""",(user,row[0])).fetchone()
    review["superseded"]=bool(latest and latest[0]!=str(key))
    return review

class Submission(BaseModel):
    id: UUID
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    scenario: Literal["accept","reject","timeout"]="accept"
    confirmed: Literal[True]
    mode: Literal["simulation"]="simulation"

async def deliver(record):
    from .missions import receive
    def save_delivery():
        with db() as con:
            con.execute("UPDATE submissions SET value=? WHERE id=? AND owner=?",
                (json.dumps(record,ensure_ascii=False),record["id"],record["owner"]))
    try:
        record["events"].append(dict(status="validating",at=time.time(),message="模拟端校验任务包"))
        record["status"]="validating"
        save_delivery()
        await asyncio.sleep(.3)
        state,code,msg,receipts=receive(record["packet"],record["scenario"])
        if state=="timeout":
            await asyncio.sleep(3)  # Explicit simulation scenario, never a real link timeout.
        record.update(status=state,code=code,receipts=receipts)
        record["events"].append(dict(status=state,at=time.time(),message=msg))
        save_delivery()
    except asyncio.CancelledError:
        record["status"]="unknown"
        record["events"].append(dict(status="unknown",at=time.time(),message="服务中断，模拟接收状态未知，请核对后重新提交。"))
        save_delivery()
        raise
    except Exception:
        record["status"]="unknown"
        record["events"].append(dict(status="unknown",at=time.time(),message="模拟处理异常，接收状态未知。"))
        save_delivery()
    finally:
        delivery_jobs.pop(record["id"],None)

@router.post("/turns/{key}/submissions",status_code=202)
async def submit_mission(key: UUID,payload: Submission,user=Depends(owner)):
    from .missions import draft
    current(user,key)
    with db() as con:old=owned_record(con,"submissions",user,payload.id)
    if old:
        if old["turn"]!=str(key) or old["revision"]!=payload.revision or old["scenario"]!=payload.scenario:
            raise HTTPException(409,"该提交编号已用于另一请求。")
        return old
    try:review=draft(current(user,key))
    except ValueError as e:raise HTTPException(409,str(e))
    if review["revision"]!=payload.revision:
        raise HTTPException(409,"任务版本已变化，请重新核对预览。")
    if len(delivery_jobs)>=4:raise HTTPException(429,"模拟端繁忙，请稍后重试。")
    record=dict(id=str(payload.id),owner=user,turn=str(key),revision=review["revision"],
        packet=review["packet"],mode="simulation",scenario=payload.scenario,status="submitted",
        events=[dict(status="submitted",at=time.time(),message="已提交至本机模拟端")],receipts=[])
    with db() as con:
        row=con.execute("SELECT sid FROM turns WHERE id=? AND owner=?",(str(key),user)).fetchone()
        newer=con.execute("""SELECT id FROM turns WHERE sid=? AND owner=? AND
            json_extract(value,'$.task.mode')='plan' AND json_extract(value,'$.status')='done'
            ORDER BY seq DESC LIMIT 1""",(row[0],user)).fetchone()
        if newer and newer[0]!=str(key):raise HTTPException(409,"该方案已有后续排程，请打开最新方案提交。")
        active=con.execute("""SELECT id FROM submissions WHERE owner=? AND turn=? AND
            json_extract(value,'$.status') IN ('submitted','validating')""",(user,str(key))).fetchone()
        if active:raise HTTPException(409,"该方案已有提交正在等待回执。")
        try:
            con.execute("INSERT INTO submissions(owner,id,turn,value) VALUES(?,?,?,?)",
                (user,str(payload.id),str(key),json.dumps(record,ensure_ascii=False)))
        except sqlite3.IntegrityError:raise HTTPException(409,"提交编号已使用。")
    delivery_jobs[record["id"]]=asyncio.create_task(deliver(record))
    return record

@router.get("/turns/{key}/submissions")
async def mission_history(key: UUID,user=Depends(owner)):
    current(user,key)
    with db() as con:
        return [json.loads(r[0]) for r in con.execute(
            "SELECT value FROM submissions WHERE owner=? AND turn=? ORDER BY seq DESC",(user,str(key)))]


class Plugin:
    def register(self, api):
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        with db() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("CREATE TABLE IF NOT EXISTS scenes(owner TEXT,id TEXT,value TEXT,PRIMARY KEY(owner,id))")
            con.execute("CREATE TABLE IF NOT EXISTS submissions(seq INTEGER PRIMARY KEY,owner TEXT,id TEXT UNIQUE,turn TEXT,value TEXT)")
            for value, in con.execute("SELECT value FROM submissions WHERE json_extract(value,'$.status') IN ('submitted','validating')").fetchall():
                r=json.loads(value)
                r["status"]="unknown"
                r["events"].append(dict(status="unknown",at=time.time(),message="服务重启，模拟接收状态未知。"))
                con.execute("UPDATE submissions SET value=? WHERE id=?",(json.dumps(r,ensure_ascii=False),r["id"]))

            con.execute(
                "CREATE TABLE IF NOT EXISTS turns(seq INTEGER PRIMARY KEY,owner TEXT,sid TEXT,id TEXT UNIQUE,value TEXT)"
            )
            con.execute("CREATE INDEX IF NOT EXISTS by_sid ON turns(owner,sid)")
            con.execute(
                """UPDATE turns SET value=json_set(value,'$.status','failed','$.error','服务重启中断了该任务，请重试。')
                            WHERE json_extract(value,'$.status')='running'"""
            )
        from .fusion import register
        register(router, owner)
        from .operations import register as register_operations
        register_operations(router, owner)
        api.register_http_router(router, prefix="/startrack")


plugin = Plugin()
