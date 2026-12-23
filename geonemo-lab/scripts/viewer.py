"""Local viewer for the Sentinel-2 samples, their raw vectors and MCP answers."""

from __future__ import annotations
import logging
from urllib.parse import urlsplit

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

from ask import ask, parse_question


def add_viewer(app, root, folder, port, index):
    async def page(request):
        return FileResponse(
            root / "ui/index.html",
            media_type="text/html",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
            },
        )

    async def metadata(request):
        return FileResponse(
            folder / "chips.json",
            media_type="application/json",
            headers={"Cache-Control": "no-store"},
        )

    async def vector(request):
        no = request.path_params["no"]
        if not 1 <= no <= len(index.members):
            return JSONResponse({"error": "切片编号超出范围。"}, status_code=404)
        member = index.members[no - 1]
        return JSONResponse(
            {
                "model": "Clay v1.5",
                "representation": "raw CLS",
                "sensor": "Sentinel-2 L2A",
                "credit": "Contains modified Copernicus Sentinel data 2021",
                "no": no,
                "id": member.artifact_id,
                "datetime": member.locator["datetime"],
                "lat": member.locator["lat"],
                "lon": member.locator["lon"],
                "shape": [1024],
                "dtype": "float32",
                "sha256_f32le": member.vector_digest,
                "vector": index.raw[no - 1].tolist(),
            },
            headers={
                "Content-Disposition": f'attachment; filename="clay-v15-chip-{no:02d}.json"',
                "Cache-Control": "no-store",
            },
        )

    async def query(request):
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"error": "请通过本机演示页面提交问题。"}, status_code=403)
        if request.headers.get("content-type", "").partition(";")[0].lower() != "application/json":
            return JSONResponse({"error": "需要 JSON 格式的问题。"}, status_code=415)
        try:
            if len(await request.body()) > 2048:
                raise ValueError("问题过长。")
            payload = await request.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("question"), str):
                raise ValueError("请输入影像检索问题。")
            question = payload["question"].strip()
            parse_question(question)
            result = await ask(question, port)
            return JSONResponse(result, headers={"Cache-Control": "no-store"})
        except ValueError as exc:
            return JSONResponse({"error": str(exc)[:160]}, status_code=400)
        except Exception:
            logging.exception("MCP search failed")
            return JSONResponse(
                {"error": "MCP 检索暂不可用，请核对服务状态后重试。"}, status_code=503
            )

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]"])
    app.routes[:0] = [
        Route("/", lambda request: RedirectResponse("/demo/")),
        Route("/demo/", page),
        Route("/demo/chips.json", metadata),
        Route("/demo/vector/{no:int}", vector),
        Route("/demo/ask", query, methods=["POST"]),
        Mount("/demo/previews", StaticFiles(directory=root / "data/sentinel2/previews")),
    ]
