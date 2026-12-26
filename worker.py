import asyncio
import logging
import os
import time
from datetime import datetime

import httpx
from redis import Redis
from redis.exceptions import ResponseError
from sqlalchemy.exc import SQLAlchemyError

import media
from assistant import run
from ops import init, sync
from store import (
    DATA,
    LA,
    Conflict,
    Parcel,
    Settings,
    Task,
    item,
    log,
    now,
    purge_history,
    select,
    transaction,
    uid,
)

url = os.getenv("REDIS_URL")
queue = Redis.from_url(url, decode_responses=True) if url else None
stream = "shopops:tasks"
group = "agents"
consumer = uid()


def schedule(local):
    if (local.hour, local.minute) < (9, 30):
        return
    today = local.date().isoformat()
    with transaction() as s:
        if item(s, Settings, 1).last == today:
            return
    with transaction(True) as s:
        cfg = item(s, Settings, 1)
        if cfg.last != today:
            s.info["trace"] = "daily-" + today
            sync(s, "09:30")
            packs = s.scalars(select(Parcel).where(Parcel.state == "待打印")).all()
            packs.sort(key=lambda p: (sorted(p.lines.items()), p.id))
            if packs:
                (DATA / f"morning-{today}.pdf").write_bytes(
                    media.labels(packs, preview=True)
                )
            log(s, "09:30", "早批清单", today, {"ids": [p.id for p in packs]})
            cfg.last = today


def publish():
    # DB outbox: publish before marking; a crash in between can only duplicate a task ID.
    with transaction() as s:
        pending = s.scalars(
            select(Task)
            .where(Task.state.in_(["queued", "running"]), Task.sent < now() - 120)
            .limit(50)
        ).all()
    for task in pending:
        if queue:
            queue.xadd(stream, {"id": task.id})
        with transaction(True) as s:
            item(s, Task, task.id).sent = now()
        if not queue:
            return task.id


def claim(key):
    with transaction(True) as s:
        task = s.get(Task, key)
        if not task or task.state in ("done", "failed"):
            return
        if task.state == "running" and task.updated > now() - 90:
            return
        task.tries += 1
        task.state = "running"
        task.updated = now()
        log(s, task.actor, "开始执行", key, {"attempt": task.tries}, trace=key)
        return task


async def process(key):
    task = claim(key)
    if not task:
        return
    start = time.monotonic()
    try:
        answer = await asyncio.wait_for(run(task), 60)
        state = "done"
    except (httpx.HTTPError, RuntimeError, TimeoutError, SQLAlchemyError) as e:
        # Worker job boundary: isolate provider/SDK failures from other tasks.
        logging.getLogger(__name__).error("Task %s: %s", key, type(e).__name__)
        answer = "任务失败，请检查模型配置或稍后重试。"
        state = "queued" if task.tries < 3 else "failed"
    with transaction(True) as s:
        current = item(s, Task, key)
        if current.tries != task.tries:
            return
        current.state = state
        current.answer = answer
        current.updated = now()
        if state == "queued":
            current.sent = 0
        log(
            s,
            task.actor,
            "任务 " + state,
            key,
            {"ms": round(1000 * (time.monotonic() - start)), "channel": task.channel},
            trace=key,
        )
    if task.channel == "feishu" and state != "queued":
        from feishu import reply

        try:
            await reply(task.actor, key, answer)
        except (httpx.HTTPError, KeyError, Conflict, ValueError):
            with transaction(True) as s:
                log(
                    s,
                    task.actor,
                    "飞书回复失败",
                    key,
                    {"result": "工作台可查询"},
                    trace=key,
                )


async def serve():
    init()
    if queue:
        try:
            queue.xgroup_create(stream, group, id="0", mkstream=True)
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise
    next_cleanup = 0
    while True:
        timestamp = now()
        if timestamp >= next_cleanup:
            purge_history(timestamp)
            next_cleanup = timestamp + 3600
        schedule(datetime.now(LA))
        key = publish()
        if queue:
            batch = queue.xautoclaim(stream, group, consumer, 90000, "0-0", count=1)[1]
            if not batch:
                events = queue.xreadgroup(
                    group, consumer, {stream: ">"}, count=1, block=1000
                )
                if not events:
                    continue
                batch = events[0][1]
            for entry, body in batch:
                await process(body["id"])
                queue.xack(stream, group, entry)
        elif key:
            await process(key)
        else:
            await asyncio.sleep(0.8)


if __name__ == "__main__":
    asyncio.run(serve())
