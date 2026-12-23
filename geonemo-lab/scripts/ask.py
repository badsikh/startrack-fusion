"""A local, deterministic B1 question client using the real MCP HTTP transport."""

from __future__ import annotations
import argparse
import asyncio
import json
import re
import unicodedata

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

DEFAULT = "找出和第 6 张切片最相似的 3 张影像"
REQUIRED = {
    "catalog_list_collections",
    "catalog_search",
    "catalog_get_record",
    "retrieval_list_corpora",
    "retrieval_contracts",
    "retrieval_list_artifacts",
    "retrieval_search",
}
NUMBER = r"[0-9]{1,4}|十[一二两三四五六七八九]?|[一二两三四五六七八九]"


def number(value):
    if value.isdecimal():
        return int(value)
    if value.startswith("十"):
        return 10 + (number(value[1:]) if len(value) > 1 else 0)
    return "零一二三四五六七八九".index(value.replace("两", "二"))


def parse_question(text: str):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()
    if len(text) > 200 or not re.search(r"相似|接近|最像|类似|相像|近邻|similar|top", text):
        raise ValueError(f"目前支持按样本编号查询相似影像。例如「{DEFAULT}」。")
    if re.search(r"多少艘|几艘|检测|识别|变化|统计|船只数量|训练|实时|昨天|上个月", text):
        raise ValueError("这里只检索同一天拍摄的相似影像，无法判定目标数量或跨期变化。")
    qr = re.search(rf"(?:第|编号|样本|切片|影像|图|chip|#)[:#]?({NUMBER})(?![0-9])", text)
    qr = qr or re.search(rf"({NUMBER})号(?:图|切片|影像)?", text)
    if not qr:
        raise ValueError("请指定参考图编号，例如「和第6张最相似的3张图」。")
    remaining = text[: qr.start()] + text[qr.end() :]
    kr = re.search(rf"(?:top|前|最相似的?|最像的?|找出|返回|给我)({NUMBER})(?![0-9])", remaining)
    kr = kr or re.search(rf"({NUMBER})(?:张|个|幅|条)", remaining)
    if re.search(r"第[0-9一二三四五六七八九十]", remaining):
        raise ValueError("每次只支持一张参考图，请指定一个编号。")
    return number(qr[1]), number(kr[1]) if kr else 3


async def workflow(session, question: str):
    query_no, limit = parse_question(question)
    await session.initialize()
    names = {t.name for t in (await session.list_tools()).tools}
    if not REQUIRED.issubset(names):
        raise RuntimeError("MCP 服务缺少所需的目录或检索工具。")
    trace = []

    async def call(name, **args):
        if name not in REQUIRED:
            raise RuntimeError("查询工具未授权。")
        res = await session.call_tool(name, args)
        if res.is_error or not isinstance(res.structured_content, dict):
            raise RuntimeError(f"MCP 工具 {name} 返回错误。")
        trace.append(name)
        return res.structured_content

    collections = (await call("catalog_list_collections"))["items"]
    if len(collections) != 1:
        raise RuntimeError("需要一个已选定的影像集。")
    corpus = collections[0]["name"]
    records, cursor = [], None
    while True:
        page = await call(
            "catalog_search", collection=corpus, limit=100, **({"cursor": cursor} if cursor else {})
        )
        records += page["items"]
        cursor = page.get("next_cursor")
        if not cursor:
            break
    if not 1 <= query_no <= len(records) or not 1 <= limit < len(records):
        raise ValueError(
            f"参考图编号范围为 1–{len(records)}，返回数量范围为 1–{len(records) - 1}。"
        )
    numbers = {r["id"]: i for i, r in enumerate(records, 1)}
    ref_id = records[query_no - 1]["id"]
    ref = await call("catalog_get_record", collection=corpus, record_id=ref_id)
    if ref["id"] != ref_id:
        raise RuntimeError("参考图的目录编号不一致。")
    corpora = (await call("retrieval_list_corpora"))["items"]
    chosen = next((c for c in corpora if c["id"] == corpus), None)
    if not chosen or chosen["counts"]["searchable_vectors"] != len(records):
        raise RuntimeError("目录与已索引的影像数不一致。")
    arts, after = [], None
    while True:
        page = await call(
            "retrieval_list_artifacts",
            corpus_id=corpus,
            limit=100,
            **({"after": after} if after else {}),
        )
        arts += page["items"]
        after = page.get("next_after")
        if not after:
            break
    if {a["artifact_id"] for a in arts} != set(numbers):
        raise RuntimeError("目录与索引没有一一对应。")
    anchor = next(a for a in arts if a["artifact_id"] == ref_id)
    contract = await call("retrieval_contracts")
    space = next(s for s in contract["spaces"] if s["id"] == anchor["space_id"])
    profile = next(p for p in contract["profiles"] if p["spaces"] == [space["id"]])
    request = {
        "corpus_id": corpus,
        "profile_id": profile["id"],
        "queries": {space["id"]: {"kind": "artifact", "artifact_id": ref_id}},
        "limit": limit + 1,
    }
    result = await call("retrieval_search", request=request)
    if result["partial"] or result["manifest_id"] != chosen["manifest_id"]:
        raise RuntimeError("索引发生变化或返回了不完整的结果，请重试。")
    rows = [m for it in result["items"] for m in it["matches"] if m["artifact_id"] != ref_id][
        :limit
    ]
    if len({m["artifact_id"] for m in rows}) != limit:
        raise RuntimeError("检索结果数量异常。")

    def view(key, metadata):
        return {
            "no": numbers[key],
            "id": key,
            **{k: metadata[k] for k in ("datetime", "lat", "lon", "preview")},
        }

    query = view(ref_id, ref["metadata"])
    matches = [dict(view(m["artifact_id"], m["locator"]), score=m["score"]) for m in rows]
    ranking = "、".join(f"第{m['no']}张（{m['score']:.4f}）" for m in matches)
    answer = (
        f"在 {len(records)} 张切片中，和第{query_no}张最相似的依次是{ranking}。"
        "括号中为余弦相似度，已排除参考图本身。"
    )
    return dict(
        question=question,
        answer=answer,
        query=query,
        matches=matches,
        tools=trace,
        collection=corpus,
        count=len(records),
        space=space,
        profile=profile["id"],
        revision=result["manifest_id"],
    )


async def ask(question: str, port=8201):
    # Open an actual MCP session. The client never reads the vectors or local metadata.
    validation_error = None
    async with httpx2.AsyncClient(
        trust_env=False, headers={"Authorization": "Bearer local"}, timeout=25
    ) as http:
        async with streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=http) as (
            reader,
            writer,
        ):
            async with ClientSession(reader, writer) as session:
                try:
                    return await workflow(session, question)
                except ValueError as exc:
                    # Leave the two AnyIO task groups normally before reporting invalid input.
                    validation_error = exc
    if validation_error is not None:
        raise validation_error
    raise RuntimeError("MCP 会话未返回结果。")


def main():
    ap = argparse.ArgumentParser(description="按参考图编号检索相似的 Sentinel-2 影像。")
    ap.add_argument("question", nargs="?", default=DEFAULT)
    ap.add_argument("--port", type=int, default=8201)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    try:
        data = asyncio.run(ask(args.question, args.port))
    except ValueError as exc:
        ap.error(str(exc))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(data["question"])
        print(" → ".join(data["tools"]))
        print(data["answer"])
        for row in [data["query"], *data["matches"]]:
            print(
                f"#{row['no']:02d}  {row['datetime'][:10]}  {row['lat']:.5f}, {row['lon']:.5f}  {row['id']}"
            )
        print("相似度不代表识别置信度，不能用来确认目标类型或数量。")


if __name__ == "__main__":
    main()
