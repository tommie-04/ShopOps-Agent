import asyncio
import hashlib
import hmac
import json
import os

import httpx
from fastapi import HTTPException

from media import photo, scan_label
from store import Task, require, transaction

ids = json.loads(os.getenv("FEISHU_USERS", "{}"))
root = "https://open.feishu.cn/open-apis"


async def auth(client):
    r = await client.post(
        root + "/auth/v3/tenant_access_token/internal",
        json={
            "app_id": os.environ["FEISHU_APP_ID"],
            "app_secret": os.environ["FEISHU_APP_SECRET"],
        },
    )
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["tenant_access_token"]}


async def ingest(body):
    token = os.getenv("FEISHU_TOKEN")
    if not token or not hmac.compare_digest(
        body.get("token", body.get("header", {}).get("token", "")), token
    ):
        raise HTTPException(403)
    if "challenge" in body:
        return {"challenge": body["challenge"]}
    event = body["event"]
    sender = event["sender"]["sender_id"]["open_id"]
    msg = event["message"]
    if sender not in ids or msg["chat_type"] != "p2p":
        raise HTTPException(403)
    key = hashlib.sha256(msg["message_id"].encode()).hexdigest()[:16]
    content = json.loads(msg["content"])
    if msg["message_type"] == "image":
        async with httpx.AsyncClient() as c:
            url = (
                root
                + "/im/v1/messages/"
                + msg["message_id"]
                + "/resources/"
                + content["image_key"]
            )
            r = await c.get(url, headers=await auth(c), params={"type": "image"})
            r.raise_for_status()
            scan = await asyncio.to_thread(scan_label, photo(r.content))
            q = scan["tracking"] or "请人工核对面单"
    elif msg["message_type"] == "text":
        q = content["text"][:500]
    else:
        return {}
    with transaction(True) as s:
        if not s.get(Task, key):
            s.add(
                Task(
                    id=key, actor=ids[sender], channel="feishu", question=q, context=""
                )
            )
    return {}


async def reply(actor, key, answer):
    target = next(k for k, v in ids.items() if v == actor)
    async with httpx.AsyncClient() as c:
        r = await c.post(
            root + "/im/v1/messages?receive_id_type=open_id",
            headers=await auth(c),
            json={
                "receive_id": target,
                "msg_type": "text",
                "content": json.dumps({"text": answer + "\n任务 " + key}),
                "uuid": key,
            },
        )
        r.raise_for_status()
        require(r.json()["code"] == 0, "飞书回复失败")
