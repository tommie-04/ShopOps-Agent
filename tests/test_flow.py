import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
import zxingcpp
from fastapi.testclient import TestClient
from PIL import Image

import market
import media
import worker
from assistant import run
from feishu import ingest
from main import app
from ops import execute, lookup, reserve
from store import (
    LA,
    Conflict,
    Event,
    Parcel,
    Settings,
    Stock,
    Task,
    Ticket,
    item,
    now,
    rows,
    transaction,
    uid,
)


def call(op, **d):
    return execute("a", op, d, uid())


def get(cls, key):
    with transaction() as s:
        return item(s, cls, key)


def ver(x):
    return {"id": x.id, "version": x.version}


def ticket():
    return get(Ticket, "RT100")


def receive():
    call("receive", tracking=next(market.returns())["tracking"])


def pack(n=0):
    return get(Parcel, "PK" + str(10000 + n))


def test_retry_and_cancel():
    p = pack(1)
    before = get(Stock, "HP-WH")
    call("print", items=[ver(p)])
    call("print", items=[ver(pack(1))], reason="纸张耗尽")
    assert get(Stock, "HP-WH").good == before.good
    assert call("simulate", event="afternoon")["added"] == 18
    assert call("sync")["added"] == 0
    assert pack(1).issue == "拦截已打印面单"
    with transaction() as s:
        assert len([e for e in rows(s, Event) if e.kind == "取消释放"]) == 1
        assert len(rows(s, Parcel)) == 54


def test_duplicate_and_shipment():
    p = pack()
    call("print", items=[ver(p)])
    d = {"items": [ver(pack())]}
    before = get(Stock, "HP-BK")
    key = uid()
    assert execute("a", "ship", d, key) == execute("a", "ship", d, key)
    with pytest.raises(Conflict):
        execute("a", "ship", {}, key)
    after = get(Stock, "HP-BK")
    assert (before.good - after.good, before.held - after.held) == (2, 2)
    assert before.good - before.held == after.good - after.held
    call("simulate", event="usps")
    assert pack(2).scan and not pack(2).shipped
    assert not pack().scan and pack().shipped
    assert get(Stock, "HP-BK").good == after.good


def test_concurrent_confirmation():
    call("print", items=[ver(pack())])
    d = {"items": [ver(pack())]}

    def confirm(user):
        try:
            execute(user, "ship", d, uid())
            return 1
        except Conflict:
            return 0

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(confirm, ["a", "b"])) == 1
    assert get(Stock, "HP-BK").good == 158


def test_last_unit():
    with transaction(True) as s:
        x = item(s, Stock, "HP-BK")
        x.good = x.held + 1

    def try_reserve(n):
        with transaction(True) as s:
            p = Parcel(
                id="P" + str(n), raw={market.code("LA-01", 0): 1}, state="需核对"
            )
            reserve(s, p, "a")
            return p.state

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(try_reserve, [1, 2])) == sorted(["待打印", "需核对"])


def test_rollback():
    with pytest.raises(Conflict):
        call("print", items=[ver(pack()), ver(pack(3))])
    assert pack().state == "待打印"


def test_excel():
    payload = media.excel({"stock": [{"sku": "HP-BK", "name": "黑色耳机", "qty": 30}]})
    d = {"mode": "补货", "ref": "IN1", "rows": media.sheet(payload)}
    call("sheet", **d)
    call("sheet", **d)
    assert get(Stock, "HP-BK").good == 190
    d["rows"][0]["qty"] = 31
    with pytest.raises(Conflict):
        call("sheet", **d)
    x = get(Stock, "HP-BK")
    call(
        "sheet",
        mode="盘点",
        reason="盘亏",
        ref="COUNT",
        rows=[{"sku": x.sku, "qty": 187, "version": x.version}],
    )
    assert get(Stock, x.sku).good == 187


def test_match(monkeypatch):
    n = next(market.returns())["tracking"]
    with transaction() as s:
        assert lookup(s, n)["verified"]
        assert not lookup(s, n[:-1])["verified"]
        assert not lookup(s, pack().tracking)["verified"]
        monkeypatch.setattr(market, "candidates", lambda q: list(market.returns())[:2])
        assert not lookup(s, n)["verified"]
    with pytest.raises(Conflict):
        receive()


def test_missing_store():
    with transaction(True) as s:
        item(s, Settings, 1).offline = "LA-02"
    with pytest.raises(Conflict):
        receive()


def test_returns():
    receive()
    with pytest.raises(Conflict):
        receive()
    call(
        "grade",
        items=[dict(**ver(ticket()), good=1, repair=1, scrap=0, defect="包装破损")],
    )
    x = get(Stock, "HP-BK")
    assert (x.good, x.inspect, x.repair) == (161, 0, 1)
    call("repair", items=[dict(**ver(ticket()), good=1, scrap=0)])
    assert get(Stock, "HP-BK").good == 162
    with pytest.raises(Conflict):
        call("submit", **ver(ticket()), draft="Missing evidence")
    for kind in ("面单", "商品"):
        call("evidence", **ver(ticket()), photo={"id": uid(), "kind": kind})
    assert call("submit", **ver(ticket()), draft="Damage")["receipt"].startswith(
        "MOCK-"
    )
    with pytest.raises(Conflict):
        call("submit", **ver(ticket()), draft="Damage")
    call("sync")
    call("sync")
    assert ticket().appeal == "成功" and get(Stock, "HP-BK").good == 162


def test_agent_guard():
    t = Task(id=uid(), at=now(), question="帮我退款", actor="a", context="")
    assert "禁止" in asyncio.run(run(t))
    with pytest.raises(Conflict):
        call("refund")
    t.question = "查库存"
    assert "HP-BK" in asyncio.run(run(t))
    with transaction() as s:
        assert [e.kind for e in rows(s, Event) if e.trace == t.id] == [
            "权限拒绝",
            "工具 inventory",
        ]


def test_worker_replay():
    key = uid()
    with transaction(True) as s:
        s.add(
            Task(
                id=key,
                question="同步订单",
                context="",
                actor="a",
                channel="web",
                state="running",
                updated=now() - 125,
            )
        )
    asyncio.run(worker.process(key))
    asyncio.run(worker.process(key))
    assert get(Task, key).state == "done" and get(Task, key).tries == 1


def test_timer():
    worker.schedule(datetime(2026, 1, 1, 9, 29, tzinfo=LA))
    assert get(Settings, 1).last == ""
    for _ in range(2):
        worker.schedule(datetime(2026, 1, 1, 9, 30, tzinfo=LA))
    with transaction() as s:
        assert sorted(e.kind for e in rows(s, Event) if e.actor == "09:30") == [
            "同步",
            "早批清单",
        ]
        assert (worker.DATA / "morning-2026-01-01.pdf").read_bytes().startswith(b"%PDF")


def test_feishu():
    data = {
        "header": {"token": "test"},
        "event": {
            "sender": {"sender_id": {"open_id": "alice"}},
            "message": {
                "message_id": "x",
                "message_type": "text",
                "chat_type": "p2p",
                "content": json.dumps({"text": "库存"}),
            },
        },
    }
    asyncio.run(ingest(data))
    asyncio.run(ingest(data))
    with transaction() as s:
        assert [t.actor for t in rows(s, Task)] == ["a"]


def test_barcode():
    n = next(market.returns())["tracking"]
    code = zxingcpp.create_barcode(n, zxingcpp.BarcodeFormat.Code128)
    im = Image.frombytes(
        "L",
        tuple(reversed(code.to_image(scale=3).shape)),
        bytes(code.to_image(scale=3)),
    )
    assert media.decode(im)[0]["text"] == n
    assert media.decode(Image.new("RGB", (80, 80))) == []


def test_http():
    with TestClient(app, headers={"X-ShopOps": "1"}) as c:
        assert c.get("/api/state").status_code == 401
        for user, pw in [("a", "alpha"), ("b", "beta")]:
            assert c.post("/api/login", json={"name": user, "password": pw}).is_success
            assert c.get("/api/state").json()["tasks"] == []
            c.post("/api/chat", json={"question": "查库存"})
        key = uid()
        assert c.post(
            "/api/action/print", json={"items": [ver(pack())], "key": key}
        ).is_success
        assert c.get("/api/pdf/" + key).content.startswith(b"%PDF")
        assert c.get("/api/export").content.startswith(b"PK")
        assert c.post("/api/action/refund", json={"key": uid()}).status_code == 409


@pytest.mark.parametrize(
    "defect,choice,phrase",
    [
        ("包装破损", "包装及商品损坏，无法二次销售", "can no longer be sold"),
        ("商品损坏无法二次销售", "商品损坏无法二次销售", "cannot be resold"),
        ("缺件", "缺少充电线", "charging cable"),
        ("缺件", "缺少充电器", "charger"),
        ("商品不符", "退回非本店商品", "not a product sold by our store"),
    ],
)
def test_appeal_templates(defect, choice, phrase):
    receive()
    if defect == "商品不符":
        with pytest.raises(Conflict):
            call(
                "grade",
                items=[dict(**ver(ticket()), good=2, repair=0, scrap=0, defect=defect)],
            )
    call(
        "grade", items=[dict(**ver(ticket()), good=0, repair=0, scrap=2, defect=defect)]
    )
    with TestClient(app, headers={"X-ShopOps": "1"}) as client:
        client.post(
            "/api/login", json={"name": "a", "password": "alpha"}
        ).raise_for_status()
        options = client.get("/api/state").json()["tickets"][0]["templates"]
    assert phrase in options[choice]
    if choice != defect:
        assert phrase not in options[defect]
    call("draft", **ver(ticket()), draft=options[choice])
    assert ticket().draft == options[choice]
    assert ticket().appeal == "待复核"
