import asyncio
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .capture import LIMIT
from .security import qr
from .storage import unprotect
from .upstream import Expired, Problem, load_ocr

ROOT = Path(__file__).resolve().parent.parent
PREFIX = "/api/v1"
LOCAL = {"127.0.0.1:8432", "localhost:8432"}


class TaskInput(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=60)
    title: str = Field(default="", max_length=60)
    mode: Literal["alert", "standby", "advance"] = "standby"
    start_at: int = Field(default=0, ge=0)


class Action(BaseModel):
    action: Literal["resume", "pause", "stop", "verify"]


class Settings(BaseModel):
    interval: int = Field(ge=10, le=3600)
    desktop: bool


class Captcha(BaseModel):
    code: str = Field(pattern=r"^([a-zA-Z0-9]{4})?$")


class Pair(BaseModel):
    token: str = Field(max_length=100)
    name: str = Field(default="手机", max_length=32)


def local(req):
    return req.client.host in ("127.0.0.1", "::1") and req.headers.get("host") in LOCAL


def create_app(engine, pairing, boot=True):
    e = engine
    p = pairing

    async def startup():
        delay = 15
        while not e.ready:
            try:
                await e.connect()
                break
            except Problem as exc:
                e.login_expired(str(exc))
                break
            except Exception:
                e.message = "网络连接失败，后台将自动重试"
                e.event("auth")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 300)

    async def warmup():
        try:
            e.ocr = await asyncio.to_thread(load_ocr)
        except Exception:
            e.note("自动识别不可用，将提示手动输入验证码", "error")
        e.event("auth")

    @asynccontextmanager
    async def lifespan(app):
        workers = []
        if boot:
            asyncio.get_running_loop().set_default_executor(
                ThreadPoolExecutor(max_workers=5)
            )
            workers = [
                asyncio.create_task(startup()),
                asyncio.create_task(warmup()),
                asyncio.create_task(e.run()),
            ]
        yield
        for w in workers:
            w.cancel()
        await asyncio.gather(*workers, return_exceptions=True)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    from fastapi import APIRouter

    api = APIRouter(prefix=PREFIX)

    @app.middleware("http")
    async def gate(req: Request, call_next):
        host = req.headers.get("host", "")
        path = req.url.path
        if not local(req) and (host != f"{p.ip}:8433" or req.url.scheme != "https"):
            return Response(status_code=403)
        origin = req.headers.get("origin")
        if origin and origin != f"{req.url.scheme}://{host}":
            return Response(status_code=403)
        if path.startswith(PREFIX):
            if req.method != "GET" and req.headers.get("x-gym") != "1":
                return Response(status_code=403)
            if not local(req):
                if path.startswith(
                    (
                        PREFIX + "/admin",
                        PREFIX + "/auth/import",
                        PREFIX + "/auth/refresh",
                    )
                ):
                    return Response(status_code=403)
                if path != PREFIX + "/pair" and not p.allowed(
                    req.cookies.get("gym", "")
                ):
                    return JSONResponse({"detail": "请使用电脑端配对码登录"}, 401)
        try:
            response = await call_next(req)
        except Exception:
            return JSONResponse({"detail": "请求失败，请检查网络和场馆服务"}, 502)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data: https://data-ps798.lptiyu.com; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @app.exception_handler(Problem)
    async def issue(req, exc):
        return JSONResponse({"detail": str(exc)}, 409)

    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(RequestValidationError)
    async def invalid(req, exc):
        return JSONResponse({"detail": "参数格式不正确，请检查输入"}, 422)

    @api.get("/auth/status")
    async def status(req: Request):
        return dict(
            connected=e.ready,
            message=e.message,
            local=local(req),
            ocr=e.ocr is not None,
            account="••••" + e.api.creds["student_num"][-4:] if e.api else "",
            paired=not local(req),
        )

    @api.post("/auth/import")
    async def import_login(file: UploadFile):
        try:
            raw = await file.read(LIMIT + 1)
            if not raw or len(raw) > LIMIT:
                raise Problem("请选择 48 MB 内的抓包文件")
            await e.connect(raw)
            return {"ok": True}
        finally:
            await file.close()

    @api.post("/auth/refresh")
    async def reconnect():
        if not e.file.is_file():
            raise Problem("请先导入登录抓包")
        await e.connect()
        return {"ok": True}

    @api.get("/venues")
    async def venues():
        if not e.ready:
            raise Expired(e.message)
        return list(e.venues.values())

    @api.get("/venues/{sid}")
    async def venue(sid: str):
        v = e.venue(sid)
        d = await e.call("details", v)
        return {**v, **{k: d[k] for k in ("description", "facilities", "services")}}

    @api.get("/venues/{sid}/slots")
    async def slots(sid: str, refresh: bool = False):
        if not e.ready:
            raise Expired(e.message)
        return await e.slots(sid, 3 if refresh else e.settings["interval"])

    @api.get("/tasks")
    async def tasks():
        return sorted(e.tasks.values(), key=lambda t: t["created"], reverse=True)

    @api.post("/tasks")
    async def create(task: TaskInput):
        return await e.create(task.mode, task.keys, task.title, task.start_at)

    @api.post("/bookings")
    async def book(task: TaskInput):
        if task.mode == "advance" or task.start_at:
            raise Problem("提前预约请创建候补任务")
        return await e.create("book", task.keys, task.title)

    @api.patch("/tasks/{tid}")
    async def manage(tid: str, action: Action):
        e.control(tid, action.action)
        return e.tasks[tid]

    @api.delete("/tasks/{tid}")
    async def remove(tid: str):
        e.control(tid, "delete")
        return {"ok": True}

    @api.get("/tasks/{tid}/captcha")
    async def captcha(tid: str):
        if tid not in e.challenge:
            raise Problem("验证码已失效")
        return Response(e.challenge[tid][1], media_type="image/png")

    @api.post("/tasks/{tid}/captcha")
    async def answer(tid: str, body: Captcha):
        await e.answer(tid, body.code)
        return e.tasks[tid]

    @api.get("/orders")
    async def orders(page: int = 1):
        if not 1 <= page <= 100:
            raise Problem("页码错误")
        return await e.call("orders", page)

    @api.get("/orders/{oid}")
    async def detail(oid: str):
        order = await e.call("detail", oid)
        if order["state"] == 6 and oid in e.orders:
            order["pay"] = unprotect(bytes.fromhex(e.orders[oid])).decode()
        return order

    @api.post("/orders/{oid}/cancel")
    async def cancel(oid: str):
        async with e.lock:
            result = await e.call("cancel", oid)
            e.cache.clear()
            e.event("orders")
            if result["state"] == 3:
                e.note(result["name"] + " · 已取消预约")
                for task in e.tasks.values():
                    if task.get("order") == oid:
                        e.save(task, "订单已取消", "done")
            return result

    @api.get("/orders/{oid}/qr")
    async def order_qr(oid: str):
        code = await e.call("detail", oid, True)
        if not code:
            raise Problem("当前订单无有效入场码")
        return Response(qr(code), media_type="image/png")

    @api.get("/notifications")
    async def notifications():
        return sorted(
            e.db.items("notice").values(), key=lambda n: n["at"], reverse=True
        )[:150]

    @api.get("/settings")
    async def settings():
        return e.settings

    @api.put("/settings")
    async def save_settings(s: Settings):
        e.settings = s.model_dump()
        e.db.put("settings", "app", e.settings)
        for t in e.tasks.values():
            if t["state"] == "watching":
                t["due"] = max(
                    t.get("start_at", 0), min(t["due"], time.time() + s.interval)
                )
                e.save(t)
        e.event("settings")
        return e.settings

    @api.get("/events")
    async def stream(req: Request):
        raw = req.cookies.get("gym", "")

        async def generate():
            cursor = e.seq
            yield f"event: sync\ndata: null\nid: {cursor}\n\n"
            heartbeat = time.time()
            while local(req) or p.allowed(raw):
                if await req.is_disconnected():
                    break
                for seq, kind, data in list(e.bus):
                    if seq > cursor:
                        yield f"id: {seq}\nevent: {kind}\ndata: {json.dumps(data)}\n\n"
                        cursor = seq
                if time.time() - heartbeat >= 15:
                    yield ": ping\n\n"
                    heartbeat = time.time()
                await asyncio.sleep(0.5)

        return StreamingResponse(generate(), media_type="text/event-stream")

    @api.post("/admin/pair")
    async def issue_pair():
        if p.ip == "127.0.0.1":
            raise Problem("未检测到局域网，请连接 Wi-Fi 并重新启动服务")
        return p.issue()

    @api.get("/admin/qr/{kind}")
    async def code(kind: str):
        if not p.token or p.until < time.time():
            raise Problem("请生成新配对码")
        value = p.public if kind == "cert" else p.url + "/#pair=" + p.token
        return Response(qr(value), media_type="image/png")

    @api.post("/pair")
    async def register(body: Pair, res: Response):
        value = p.redeem(body.token, body.name)
        if not value:
            raise Problem("配对码已使用或过期，请在电脑上重新生成")
        res.set_cookie(
            "gym", value, secure=True, httponly=True, samesite="strict", max_age=2592000
        )
        return {"ok": True}

    @api.get("/admin/devices")
    async def devices():
        return list(p.devices.values())

    @api.delete("/admin/devices/{key}")
    async def revoke(key: str):
        p.revoke(key)
        return {"ok": True}

    app.include_router(api)
    app.mount(
        "/",
        StaticFiles(directory=ROOT / "dist", html=True, check_dir=False),
        name="web",
    )
    return app


def certificate_app(p):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/BUPT-GYM.cer")
    async def certificate():
        if not p.token or time.time() > p.until:
            raise HTTPException(404)
        return Response(
            (p.db.root / "BUPT-GYM.cer").read_bytes(),
            media_type="application/x-x509-ca-cert",
            headers={"Cache-Control": "no-store"},
        )

    return app
