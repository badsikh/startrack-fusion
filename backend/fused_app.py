"""QwenPaw entry point with a same-origin, archive-only Startrack planning API."""
import asyncio
from collections import OrderedDict
from pathlib import Path
import json
import os
import re
import sys
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.routing import Mount

from catalog import catalog, identify, locations, mentioned, public_location, sources
from qwenpaw.app._app import app
from startrack import intent, missions

planning = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
# Keep QwenPaw's normal lifespan, middleware and SPA fallback.
app.router.routes.insert(0, Mount("/api/fusion/planning", app=planning))
worker = Path(__file__).with_name("planning_worker.py")
slots = asyncio.Semaphore(2)
plans = OrderedDict()


def remember(cache, key, value):
    cache[key] = value
    cache.move_to_end(key)
    if len(cache) > 128:
        cache.popitem(last=False)


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    date: str = Field(max_length=10)
    targets: list[str] = Field(default_factory=list, max_length=8)
    prompt: str = Field(default="", max_length=600)


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str = Field(pattern="^[a-f0-9]{64}$")
    scenario: Literal["accept", "reject", "timeout"] = "accept"


@planning.get("/catalog")
def get_catalog():
    return catalog()


def simple_prompt(text):
    """Return a complete, unambiguous local edit, or defer to the team's interpreter."""
    remainder = text
    changes = {}
    matches = re.findall(r"(?<!\d)(20\d{2})[-年/](\d{1,2})[-月/](\d{1,2})日?", remainder)
    if len(matches) > 1:
        return None
    if matches:
        year, month, day = matches[0]
        changes["day"] = f"{year}-{int(month):02d}-{int(day):02d}"
        remainder = re.sub(r"(?<!\d)20\d{2}[-年/]\d{1,2}[-月/]\d{1,2}日?", "", remainder)
    targets = mentioned(remainder)
    if targets:
        changes["targets"] = [locations()[i]["name"] for i in targets]
        for ident in targets:
            place = locations()[ident]
            for word in sorted([place["name"], *place["aliases"]], key=len, reverse=True):
                remainder = remainder.replace(word,"")
    words = "请帮我 帮我 查一下 计算一下 请问 查找 查询 规划 成像 拍摄 排程 窗口 时段 时机 合适 最佳 最优 推荐 观测 遥感 卫星 任务 目标 地点 地区 安排 监测 一次 机会 可以 哪些 查 看看 给出 生成 哪个 什么时候 何时 当日 当天 一下 获取 查看 环境 水域 水质 湖泊 涵盖 多个 方案 北京时间 请 于 在 为 的 并 且 及 和 与 、".split()
    for word in sorted(words,key=len,reverse=True):
        remainder = remainder.replace(word,"")
    return None if re.search(r"[\w]",remainder) else intent.Edit(mode="plan",**changes)


async def resolve(query):
    known = sources()
    if query.date not in known:
        raise ValueError("所选日期没有完整归档，请从可查询日期中选择。")
    initial = identify(query.targets) if query.targets else []
    previous = {"day": query.date, "targets":[p["name"] for p in initial],
                "angle":10.0, "sun":15.0, "gap":120}
    edit = simple_prompt(query.prompt)
    if edit is None:
        try:
            edit = await asyncio.wait_for(intent.interpret(
                query.prompt, [], previous, {"available_days":sorted(known)}), timeout=45)
        except (ValueError, TimeoutError) as exc:
            raise ValueError("自然语言条件未能解析。可以直接选择日期和地点，或使用“查询杭州西湖和太湖的成像窗口”。") from exc
        except Exception as exc:
            raise HTTPException(503, "自然语言解析服务未就绪，可直接选择日期和地点。") from exc
    if edit.mode == "reply":
        raise ValueError(edit.answer or "请补充观测地点和查询日期。")
    if edit.mode not in ("plan","windows"):
        raise ValueError("这个面板用于查询成像窗口和多目标排程。")
    unsupported = set(edit.model_dump(exclude_none=True)) - {
        "mode","targets","angle","sun","gap","start","finish","day","last","answer","sats","exclude","ga","repeat","motion","warmup","cooldown"
    }
    if unsupported:
        raise ValueError("该归档查询不支持这些附加条件："+"、".join(sorted(unsupported))+"。")
    day = edit.day or query.date
    if day not in known or (edit.last and edit.last!=day):
        raise ValueError("请选择有归档的单个北京时间日期。")
    selected = identify(edit.targets if edit.targets is not None else previous["targets"])
    edit = edit.model_copy(update={"mode":"plan","targets":[p["name"] for p in selected]})
    source = known[day]
    archives = {k:v["file"] for k,v in known.items() if v["type"]=="archive"}
    task = intent.task_from(edit, previous, {**source,"days":[day]}, archives)
    task["source"] = source
    return {"task":task,"targets":[public_location(p) for p in selected],
            "labels":{p["name"]:p["origin"] for p in selected}}


@planning.post("/plan")
async def plan(query: PlanInput):
    try:
        request = await resolve(query)
    except (ValidationError,ValueError) as exc:
        raise HTTPException(422,str(exc)) from exc
    key = json.dumps(request,sort_keys=True,ensure_ascii=False)
    if key in plans:
        return plans[key]
    async with slots:
        if key in plans:
            return plans[key]
        process = await asyncio.create_subprocess_exec(
            sys.executable,str(worker),stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,env={**os.environ,"OPENBLAS_NUM_THREADS":"1","OMP_NUM_THREADS":"1","PYTHONDONTWRITEBYTECODE":"1"})
        try:
            stdout,_ = await asyncio.wait_for(process.communicate(key.encode()),timeout=120)
        except TimeoutError as exc:
            raise HTTPException(503,"归档运算超时，请减少目标后重试。") from exc
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if process.returncode or not stdout:
            raise HTTPException(503,"星轨计算模块未就绪，请检查规划依赖和归档数据。")
        result=json.loads(stdout)
        if "error" in result:
            raise HTTPException(422,result["error"])
        remember(plans,key,result)
        return result


@planning.post("/receipt")
async def receipt(query: ReceiptInput):
    packet = next((r["mission"]["packet"] for r in plans.values() if r["mission"] and r["mission"]["revision"] == query.revision), None)
    if not packet:
        raise HTTPException(404,"该排程已过期，请重新计算。")
    status,code,message,items=missions.receive(packet,query.scenario)
    return dict(mode="simulation",status=status,code=code,message=message,items=items)
