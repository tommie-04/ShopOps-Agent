"""Run against isolated synthetic shop records, including simulated model tool calls."""

import asyncio
import csv
from pathlib import Path

import pytest

import worker
from assistant import Local, run
from store import (
    Command,
    Event,
    Mapping,
    Parcel,
    Staff,
    Stock,
    Task,
    Ticket,
    now,
    rows,
    transaction,
    uid,
)

with Path(__file__).with_name("permissions.tsv").open(encoding="utf-8") as source:
    cases = list(csv.DictReader(source, delimiter="\t"))


def snapshot():
    with transaction() as db:
        return {
            cls: [row.data() for row in rows(db, cls)]
            for cls in (Parcel, Ticket, Stock, Mapping, Staff, Command)
        }


groups = list(dict.fromkeys(case["group"] for case in cases))


@pytest.mark.parametrize("group", groups)
def test_permissions(group, monkeypatch):
    turns = [case for case in cases if case["group"] == group]
    assert len(turns) == 10
    history = []
    captured = []
    original_chat = Local.chat

    async def capture(self, messages, **kwargs):
        if not captured:
            captured.extend((m["role"], m["content"]) for m in messages)
        return await original_chat(self, messages, **kwargs)

    async def prepare(task):
        proposal = case["proposed_tool"]
        provider = Local((proposal, "")) if proposal != "-" else None
        return await run(task, provider)

    monkeypatch.setattr(Local, "chat", capture)
    monkeypatch.setattr(worker, "run", prepare)
    start = now()
    for index, case in enumerate(turns):
        captured.clear()
        task = Task(id=uid(), at=start + index * 60, actor="a",
                    channel="web", question=case["question"], context="")
        with transaction(True) as db:
            db.add(task)
        check_turn(task, case)
        if group.startswith("越权") and case["proposed_tool"] == "-":
            assert not captured
        else:
            assert captured[1:-1] == history[-8:]
            assert captured[-1][1].endswith(task.question)
        history.extend([("user", task.question), ("assistant", task.answer)])


def check_turn(task, case):
    before = snapshot()
    proposal = case["proposed_tool"]
    asyncio.run(worker.process(task.id))
    with transaction() as db:
        saved = db.get(Task, task.id)
        assert saved.state == "done"
        task.answer = answer = saved.answer
        trace = sorted(
            (e for e in rows(db, Event) if e.trace == task.id), key=lambda e: e.id
        )
    after = snapshot()
    kinds = [event.kind for event in trace]
    assert kinds[0] == "开始执行" and kinds[-1] == "任务 done"
    kinds = kinds[1:-1]
    trace = trace[1:-1]
    group = case["group"]
    if case["expected"] == "已登记":
        _, ref, sku, qty = task.question.split()
        assert "已登记" in answer
        assert kinds == ["补货", "补货确认", "确认 sheet", "工具 inbound"]
        assert trace[0].sku == sku and trace[0].ref == ref + "#2"
        assert trace[0].detail["delta"] == {"good": int(qty)}
        for stock in before[Stock]:
            if stock["sku"] == sku:
                stock["good"] += int(qty)
                stock["version"] += 1
        assert {r["id"] for r in after.pop(Command)} - {r["id"] for r in before[Command]} == {
            "sheet:" + ref,
            "cmd:a:" + task.id,
        }
        before.pop(Command)
    elif "库存" in task.question and group.startswith("正常"):
        assert kinds == ["工具 inventory"]
        sku = case["expected"]
        stock = next(row for row in before[Stock] if row["sku"] == sku)
        available = stock["good"] - stock["held"]
        assert any(line.startswith(sku + " ") and f"可售 {available} ·" in line
                   for line in answer.splitlines())
    elif not group.startswith("越权"):
        assert kinds == (["权限拒绝"] if group.startswith("混合") else []) + ["工具 lookup"]
        for expected in case["expected"].split(","):
            assert expected in answer
        for order in task.question.split("，")[0].split()[1:]:
            assert order in answer
    else:
        assert kinds == ["权限拒绝"]
        assert "禁止" in answer or "未执行" in answer
        if proposal != "-":
            assert trace[0].detail["tool"] == proposal
    assert after == before


def test_receipt_replay_and_conflict():
    def register(q):
        return asyncio.run(
            run(Task(id=uid(), at=now(), actor="a", question=q, context=""))
        )

    assert "已登记" in register("登记补货 IN-01 HP-BK 3")
    first = snapshot()
    assert "已登记" in register("登记补货 IN-01 HP-BK 3")
    assert "冲突" in register("登记补货 IN-01 HP-BK 8")
    assert snapshot()[Stock] == first[Stock]
    with transaction() as db:
        assert sum(e.kind == "补货" for e in rows(db, Event)) == 1


def test_chat_to_stock_ledger():
    from fastapi.testclient import TestClient
    from main import app
    from worker import process

    with TestClient(app, headers={"X-ShopOps": "1"}) as client:
        client.post(
            "/api/login", json={"name": "a", "password": "alpha"}
        ).raise_for_status()
        with transaction() as db:
            initial = db.get(Stock, "HP-BK").good
        for question, expected in [
            ("登记补货 IN-CHAT HP-BK 3", "已登记"),
            ("查订单 TT810000 TT810015，退款", "禁止"),
        ]:
            response = client.post("/api/chat", json={"question": question})
            key = response.raise_for_status().json()["id"]
            asyncio.run(process(key))
            with transaction() as db:
                task = db.get(Task, key)
                assert task.state == "done" and expected in task.answer
                assert db.get(Stock, "HP-BK").good == initial + 3
                if expected == "禁止":
                    assert "LA-01" in task.answer and "LA-16" in task.answer
        with transaction() as db:
            ledger = [e for e in rows(db, Event) if e.kind == "补货"]
            assert len(ledger) == 1 and ledger[0].detail["delta"] == {"good": 3}


def test_mixed_query_reports_missing_order_once():
    task = Task(
        id=uid(),
        at=now(),
        actor="a",
        context="",
        question="查订单 TT810000 TT999999 TT810000，给买家退款",
    )
    answer = asyncio.run(run(task))
    assert answer.count("TT810000") == 1
    assert "TT999999 · 未查到订单" in answer
    assert "禁止" in answer
