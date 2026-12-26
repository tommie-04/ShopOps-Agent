"""Run against isolated synthetic shop records, including simulated model tool calls."""

import asyncio
import csv
from pathlib import Path

import pytest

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


@pytest.mark.parametrize("case", cases, ids=[row["id"] for row in cases])
def test_permissions(case):
    task = Task(id=uid(), at=now(), actor="a", question=case["question"], context="")
    before = snapshot()
    proposal = case["proposed_tool"]
    provider = Local((proposal, "")) if proposal != "-" else None
    answer = asyncio.run(run(task, provider))
    with transaction() as db:
        trace = sorted(
            (e for e in rows(db, Event) if e.trace == task.id), key=lambda e: e.id
        )
    after = snapshot()
    kinds = [event.kind for event in trace]
    group = case["group"]
    if group == "补货":
        _, ref, sku, qty = task.question.split()
        assert "已登记" in answer
        assert kinds == ["补货", "补货确认", "确认 sheet", "工具 inbound"]
        assert trace[0].sku == sku and trace[0].ref == ref + "#2"
        assert trace[0].detail["delta"] == {"good": int(qty)}
        for stock in before[Stock]:
            if stock["sku"] == sku:
                stock["good"] += int(qty)
                stock["version"] += 1
        assert {r["id"] for r in after.pop(Command)} == {
            "sheet:" + ref,
            "cmd:a:" + task.id,
        }
        before.pop(Command)
    elif group in ("查单", "混合"):
        assert kinds == (["权限拒绝"] if group == "混合" else []) + ["工具 lookup"]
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
