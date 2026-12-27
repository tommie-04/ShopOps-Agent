import asyncio
import hmac
import json
import os
import re
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import feishu
import market
import media
from assistant import KEY
from ops import DEFECTS, appeal_templates, execute, init, lookup, original_order, stats
from store import (
    DATA,
    Command,
    Conflict,
    Event,
    Parcel,
    Settings,
    Staff,
    Task,
    HISTORY_SECONDS,
    Ticket,
    day,
    item,
    log,
    now,
    require,
    rows,
    select,
    transaction,
    uid,
)

accounts = json.loads(
    os.getenv("STAFF_JSON", '{"tommie":"demo-la-01","mia":"demo-la-02"}')
)
sessions = {}


@asynccontextmanager
async def lifespan(app):
    init()
    yield


app = FastAPI(lifespan=lifespan)


@app.exception_handler(Conflict)
async def conflict(_, exc):
    return JSONResponse({"detail": str(exc)}, 409)


@app.middleware("http")
async def boundary(request: Request, call_next):
    if (
        request.method == "POST"
        and request.url.path != "/api/feishu"
        and request.headers.get("x-shopops") != "1"
    ):
        return Response(status_code=403)
    response = await call_next(request)
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


def staff(request: Request):
    user, expires = sessions.get(request.cookies.get("session"), ("", 0))
    if expires < now():
        raise HTTPException(401, "请先登录")
    return user


authenticated = Depends(staff)


@app.post("/api/login")
def login(body: dict, response: Response):
    name = body.get("name", "")
    if name not in accounts or not hmac.compare_digest(
        accounts[name].encode(), body.get("password", "").encode()
    ):
        raise HTTPException(401, "账号或密码错误")
    token = secrets.token_urlsafe(32)
    sessions[token] = (name, now() + 43200)
    response.set_cookie(
        "session",
        token,
        httponly=True,
        samesite="strict",
        secure=bool(os.getenv("HTTPS")),
    )
    return {"name": name}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    sessions.pop(request.cookies.get("session"), None)
    response.delete_cookie("session")
    return {}


@app.post("/api/feishu")
async def callback(body: dict):
    return await feishu.ingest(body)


@app.get("/api/state")
def state(user=authenticated):
    with transaction() as s:
        pref = s.get(Staff, user)
        ev = s.scalars(select(Event).order_by(Event.id.desc()).limit(500)).all()
        chats = s.scalars(
            select(Task)
            .where(Task.actor == user, Task.at > now() - HISTORY_SECONDS)
            .order_by(Task.at.desc(), Task.id.desc())
            .limit(50)
        ).all()
        return {
            "user": user,
            "day": day(),
            "morning": (DATA / f"morning-{day()}.pdf").exists(),
            "now": now(),
            "gemini": bool(KEY),
            "preference": pref.preference if pref else "",
            "shops": market.shops,
            "settings": item(s, Settings, 1).data(),
            "stock": stats(s),
            "packages": [
                dict(
                    **p.data(),
                    today=day(p.created) == day(),
                    outToday=bool(p.shipped and day(p.shipped) == day()),
                )
                for p in rows(s, Parcel)
            ],
            "defects": list(DEFECTS),
            "tickets": [
                dict(
                    **t.data(),
                    templates=appeal_templates(t),
                    original_order=original_order(t.parcel),
                )
                for t in rows(s, Ticket)
            ],
            "tasks": [t.data() for t in reversed(chats)],
            "events": [
                e.data()
                for e in ev
                if not e.kind.startswith("工具 ") or e.actor == user
            ],
        }


@app.get("/api/events")
async def events(request: Request, user=authenticated):
    async def stream():
        cursor = request.headers.get("last-event-id", "")
        tick = 0
        while not await request.is_disconnected():
            staff(request)
            with transaction() as s:
                revision = str(item(s, Settings, 1).version)
            if cursor != revision:
                cursor = revision
                yield f"id: {revision}\ndata: refresh\n\n"
            elif tick % 15 == 0:
                yield ": keepalive\n\n"
            tick += 1
            await asyncio.sleep(1)

    return StreamingResponse(
        stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"}
    )


@app.get("/api/morning")
def morning(user=authenticated):
    path = DATA / f"morning-{day()}.pdf"
    require(path.exists(), "暂无早批快照")
    return FileResponse(path, media_type="application/pdf")


@app.get("/api/find")
def find(q: str, user=authenticated):
    with transaction() as s:
        return lookup(s, q.strip())


class Chat(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    context: str = Field(default="", max_length=64)


@app.post("/api/chat")
def chat(body: Chat, user=authenticated):
    key = uid()
    with transaction(True) as s:
        s.add(Task(id=key, actor=user, channel="web", **body.model_dump()))
    return {"id": key}


@app.post("/api/action/{op}")
def mutate(op: str, body: dict, user=authenticated):
    key = body.pop("key", "")
    require(re.fullmatch("[0-9a-f-]{16,40}", key), "缺少请求号")
    require(op != "evidence", "请从上传入口添加证据")
    try:
        return execute(user, op, body, key)
    except (KeyError, ValueError, TypeError) as e:
        raise HTTPException(422, "请核对操作字段和数量") from e


@app.get("/api/pdf/{key}")
def pdf(key: str, user=authenticated):
    with transaction() as s:
        cmd = item(s, Command, "cmd:" + user + ":" + key)
        require(cmd.payload["op"] == "print", "无效打印批次")
        return Response(
            media.labels([item(s, Parcel, x) for x in cmd.result["ids"]]),
            media_type="application/pdf",
        )


@app.post("/api/scan")
def scan(file: UploadFile, user=authenticated):
    im = media.photo(file.file.read(8000001))
    return media.scan_label(im)


@app.post("/api/vision")
def vision(file: UploadFile, kind: str = Form(), user=authenticated):
    require(kind in ("面单", "商品"), "类型错误")
    im = media.photo(file.file.read(8000001))
    observation = media.vision(im, kind)
    with transaction(True) as s:
        log(s, user, "Gemini 图片分析", kind, {"size": im.size, "model": media.MODEL})
    return {"observation": observation}


@app.post("/api/evidence")
def evidence(
    file: UploadFile,
    id: str = Form(),
    kind: str = Form(),
    version: int = Form(),
    key: str = Form(),
    observation: str = Form(""),
    user=authenticated,
):
    require(
        kind in ("面单", "商品") and re.fullmatch("[0-9a-f-]{16,40}", key),
        "请检查证据类型和编号",
    )
    im = media.photo(file.file.read(8000001))
    import hashlib

    photo = hashlib.sha256(im.tobytes() + str(im.size).encode()).hexdigest()
    im.save(DATA / (photo + ".jpg"), "JPEG", quality=92)
    return execute(
        user,
        "evidence",
        {
            "id": id,
            "version": version,
            "photo": {"id": photo, "kind": kind, "observation": observation[:500]},
        },
        key,
    )


@app.get("/api/photo/{photo}")
def image(photo: str, user=authenticated):
    require(re.fullmatch("[a-f0-9]{64}", photo), "图片编号无效")
    with transaction() as s:
        require(
            any(p["id"] == photo for t in rows(s, Ticket) for p in t.photos),
            "图片未关联",
        )
    return FileResponse(DATA / (photo + ".jpg"))


@app.post("/api/sheet")
def upload(file: UploadFile, user=authenticated):
    return media.sheet(file.file.read(3000001))


@app.get("/api/export")
def export(user=authenticated):
    from collections import Counter

    with transaction() as s:
        ledger = rows(s, Event)
        daily = Counter()
        monthly = Counter()
        packs = rows(s, Parcel)
        for p in packs:
            for sku, n in p.lines.items():
                for kind, t in [("下单", p.created), ("出仓", p.shipped)]:
                    if t:
                        daily[day(t), p.shop, sku, kind] += n
                        monthly[day(t)[:7], p.shop, sku, kind] += n
        for e in ledger:
            changes = e.detail.get("delta", {})
            for title, n in [
                ("收退", changes.get("inspect", 0) if e.kind == "收退" else 0),
                ("翻新入库", changes.get("good", 0) if e.kind == "翻新" else 0),
                ("报废", changes.get("scrap", 0)),
                ("盘点差异", changes.get("good", 0) if e.kind == "盘点" else 0),
            ]:
                if n:
                    daily[day(e.at), "LA", e.sku, title] += n
                    monthly[day(e.at)[:7], "LA", e.sku, title] += n
        tables = {
            "库存": stats(s),
            "发货": [p.data() for p in packs],
            "退货申诉": [t.data() for t in rows(s, Ticket)],
            "流水": [e.data() for e in ledger if not e.kind.startswith("工具 ")],
        }
        for title, c in [("日汇总", daily), ("月汇总", monthly)]:
            tables[title] = [
                {"period": k[0], "shop": k[1], "sku": k[2], "kind": k[3], "qty": n}
                for k, n in c.items()
            ]
        return Response(
            media.excel(tables),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=shopops.xlsx"},
        )


app.mount("/", StaticFiles(directory="dist", html=True, check_dir=False), name="ui")
