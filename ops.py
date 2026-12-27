import re
from collections import Counter
from datetime import datetime, timedelta

import market
from store import (
    LA,
    Base,
    Command,
    Event,
    Mapping,
    Parcel,
    Settings,
    Staff,
    Stock,
    Ticket,
    day,
    engine,
    item,
    log,
    now,
    require,
    rows,
    select,
    transaction,
    uid,
)


def init():
    Base.metadata.create_all(engine)
    with transaction() as s:
        if s.get(Settings, 1):
            return
        s.add(Settings(id=1))
        for i, (sku, name, qty) in enumerate(market.catalog):
            s.add(Stock(sku=sku, name=name, good=qty))
            log(s, "Mock", "期初", "DEMO", {"good": qty}, sku)
            for shop in market.shops:
                s.add(Mapping(code=market.code(shop, i), sku=sku))
        s.flush()
        sync(s, "Mock")


def change(s, user, kind, ref, sku, **delta):
    x = item(s, Stock, sku)
    before = {k: getattr(x, k) for k in delta}
    for k, n in delta.items():
        require(getattr(x, k) + n >= 0, "数量不足，请刷新核对")
        setattr(x, k, getattr(x, k) + n)
    require(x.good >= x.held, "实存不能小于已预占数量")
    x.version += 1
    log(
        s,
        user,
        kind,
        ref,
        {"before": before, "delta": delta, "after": {k: getattr(x, k) for k in delta}},
        sku,
    )


def reserve(s, p, user, review=False):
    lines = Counter()
    for code, n in p.raw.items():
        m = s.get(Mapping, code)
        if not m:
            p.issue = "未映射 " + code
            return
        lines[m.sku] += n
    p.lines = dict(lines)
    if p.note and not review:
        p.issue = p.note
        return
    for sku, n in lines.items():
        x = item(s, Stock, sku)
        if x.good - x.held < n:
            p.issue = "缺货 " + sku
            return
    for sku, n in lines.items():
        change(s, user, "预占", p.id, sku, held=n)
    p.state = "待打印"
    p.issue = ""


def sync(s, user):
    cfg = item(s, Settings, 1)
    cfg.synced = now()
    batch = uid()
    added = []
    for data, canceled in market.orders(cfg.wave):
        if data["shop"] == cfg.offline:
            continue
        p = s.get(Parcel, data["id"])
        if p is None:
            p = Parcel(**data, state="需核对", lines={}, batch=batch)
            s.add(p)
            s.flush()
            if not canceled:
                reserve(s, p, user)
            added.append(p.id)
        if canceled and p.state not in ("已取消", "已出仓"):
            if p.state in ("待打印", "已打印"):
                for sku, n in p.lines.items():
                    change(s, user, "取消释放", p.id, sku, held=-n)
            p.issue = "拦截已打印面单" if p.printed else ""
            p.state = "已取消"
            p.version += 1
        if (
            cfg.scanned
            and not p.scan
            and (p.shipped or p.id == "PK10002")
            and p.id != "PK10000"
        ):
            p.scan = now()
            p.version += 1
            log(s, user, "USPS 扫件", p.id, {"scan": p.scan})
    for t in rows(s, Ticket):
        if t.shop == cfg.offline:
            continue
        status, feedback = market.status(t)
        if status != t.appeal:
            t.appeal, t.feedback = status, feedback
            t.version += 1
            log(s, user, "申诉进度", t.id, {"status": status, "feedback": feedback})
    log(s, user, "同步", batch, {"added": added, "offline": cfg.offline})
    return {"added": len(added), "batch": batch, "offline": cfg.offline}


def original_order(parcel):
    return "TT-HIST-" + parcel.split("-")[-1]


def lookup(s, q):
    require(q and len(q) <= 64, "请输入完整编号")
    matches = s.scalars(
        select(Parcel).where(
            (Parcel.id == q) | (Parcel.tracking == q) | (Parcel.order == q)
        )
    ).all()
    cached = s.scalars(
        select(Ticket).where((Ticket.tracking == q) | (Ticket.id == q))
    ).all()
    offline = item(s, Settings, 1).offline
    returns = [
        {k: getattr(t, k) for k in ("id", "tracking", "parcel", "shop", "qty", "sku")}
        for t in cached
    ]
    if not returns:
        returns = [r for r in market.candidates(q) if r["shop"] != offline]
    for r in returns:
        r["original_order"] = original_order(r["parcel"])
    return {
        "packages": [x.data() for x in matches],
        "returns": returns,
        "verified": len(returns) == 1 and not matches and (bool(cached) or not offline),
        "missing": offline if not cached else "",
        "source": "店铺退货记录 · 运单号匹配",
    }


def stats(s):
    today = datetime.now(LA).date()
    sales = Counter()
    for p in rows(s, Parcel):
        if (
            p.shipped
            and (today - timedelta(days=7)).isoformat()
            <= day(p.shipped)
            < today.isoformat()
        ):
            sales.update(p.lines)
    first = s.scalar(select(Event.at).order_by(Event.id).limit(1))
    full = first and day(first) <= (today - timedelta(days=7)).isoformat()
    result = []
    for x in rows(s, Stock):
        n = sales[x.sku]
        free = x.good - x.held
        result.append(
            dict(
                **x.data(),
                free=free,
                sales=n,
                avg=round(n / 7, 2) if full else None,
                days=round(free * 7 / n, 1) if full and n else None,
            )
        )
    return result


def integer(n, limit=100000):
    require(type(n) == int and 0 <= n <= limit, "数量必须为范围内整数")
    return n


def checked(s, cls, row):
    x = item(s, cls, row.get("id", ""))
    require(x.version == row.get("version"), "单据有变化，请刷新后重新确认")
    x.version += 1
    return x


def load_sheet(s, user, d):
    ref = d["ref"]
    require(re.fullmatch(r"[\w.-]{1,64}", ref), "请填写唯一单据号")
    mode = d["mode"]
    require(mode in ("期初", "补货", "盘点"), "类型错误")
    require(d["rows"] and len(d["rows"]) <= 1000, "请核对行数")
    normalized = {
        **d,
        "rows": [{k: r.get(k) for k in ("sku", "name", "qty")} for r in d["rows"]],
    }
    receipt = "sheet:" + ref
    old = s.get(Command, receipt)
    if old:
        require(old.payload == normalized, "单据已存在，内容冲突")
        return old.result
    seen = set()
    for i, r in enumerate(d["rows"], 2):
        sku = r["sku"]
        require(
            re.fullmatch("[A-Za-z0-9_-]{1,64}", sku) and sku not in seen,
            "SKU 重复或格式错误",
        )
        seen.add(sku)
        n = integer(r["qty"])
        x = s.get(Stock, sku)
        if mode == "期初":
            require(not x and r.get("name"), "期初仅导入新 SKU，已有库存请盘点")
            s.add(Stock(sku=sku, name=r["name"]))
            s.flush()
        if mode == "盘点":
            require(
                x and x.version == r.get("version") and d.get("reason", "").strip(),
                "库存变化或缺少调整原因",
            )
            n -= x.good
        change(s, user, mode, ref + "#" + str(i), sku, good=n)
    log(s, user, mode + "确认", ref, {"reason": d.get("reason"), "lines": len(seen)})
    result = {"count": len(seen)}
    s.add(Command(id=receipt, payload=normalized, result=result))
    return result


def action(s, user, op, d):
    cfg = item(s, Settings, 1)
    if op == "sync":
        return sync(s, user)
    if op == "simulate":
        if d["event"] == "afternoon":
            cfg.wave = 1
        if d["event"] == "usps":
            cfg.scanned = 1
        return sync(s, user)
    if op == "settings":
        require(d["offline"] in ["", *market.shops], "店铺无效")
        cfg.offline = d["offline"]
        cfg.scanHours = integer(d["scanHours"], 720)
        cfg.dueHours = integer(d["dueHours"], 720)
        pref = s.get(Staff, user)
        if not pref:
            pref = Staff(id=user)
            s.add(pref)
        pref.preference = d["preference"][:256]
        return {}
    if op == "low":
        item(s, Stock, d["sku"]).low = integer(d["low"])
        return {}
    if op == "sheet":
        return load_sheet(s, user, d)
    if op in ("ship", "print", "review"):
        require(d["items"], "未选择包裹")
        ids = []
        for row in d["items"]:
            p = checked(s, Parcel, row)
            ids.append(p.id)
            if op == "review":
                require(p.state == "需核对", "无需复核")
                for code, sku in d.get("mapping", {}).items():
                    require(code in p.raw and not s.get(Mapping, code), "映射已存在")
                    item(s, Stock, sku)
                    s.add(Mapping(code=code, sku=sku))
                    log(s, user, "映射", code, {}, sku)
                reserve(s, p, user, True)
                require(not p.issue, p.issue)
            if op == "print":
                require(
                    p.state == "待打印"
                    or (p.state == "已打印" and d.get("reason", "").strip()),
                    "补打请注明原因",
                )
                p.state = "已打印"
                p.printed = now()
            if op == "ship":
                require(p.state == "已打印", "仅能确认已打印包裹")
                for sku, n in p.lines.items():
                    change(s, user, "出仓", p.id, sku, good=-n, held=-n)
                p.state = "已出仓"
                p.shipped = now()
        log(s, user, op, s.info["trace"], {"ids": ids, "reason": d.get("reason")})
        return {"ids": ids}
    if op == "receive":
        found = lookup(s, d["tracking"])
        require(found["verified"], "退件信息不唯一或未核验")
        r = found["returns"][0].copy()
        r.pop("original_order")
        require(not s.get(Ticket, r["id"]), "已收货")
        t = Ticket(**r, pending=r["qty"], state="待质检", deadline=now() + 3 * 86400)
        s.add(t)
        change(s, user, "收退", t.id, t.sku, inspect=t.qty)
        return {"id": t.id}
    if op in ("grade", "repair"):
        require(d["items"], "未选择退件")
        for row in d["items"]:
            t = checked(s, Ticket, row)
            a = integer(row["good"])
            b = integer(row["scrap"])
            if op == "grade":
                c = integer(row["repair"])
                require(a + b + c == t.pending > 0, "数量与待质检不符")
                t.defect = row["defect"]
                require(
                    t.defect in DEFECTS and (not b + c or t.defect != "正常"),
                    "请核对瑕疵原因",
                )
                if t.defect == "商品不符":
                    require(a == 0 and c == 0, "商品不符，不能计入原 SKU 的合格或翻新库存")
                change(
                    s,
                    user,
                    "质检",
                    t.id,
                    t.sku,
                    inspect=-t.pending,
                    good=a,
                    repair=c,
                    scrap=b,
                )
                t.pending = 0
                t.repair = c
            else:
                require(0 < a + b <= t.repair, "数量与待翻新不符")
                change(s, user, "翻新", t.id, t.sku, repair=-a - b, good=a, scrap=b)
                t.repair -= a + b
            t.state = "待翻新" if t.repair else "已处理"
        return {}
    if op in ("evidence", "draft", "submit"):
        t = checked(s, Ticket, d)
        require(t.appeal in ("待准备", "待复核", "待补证"), "当前状态不可修改")
        if op == "evidence":
            require(
                all(p["id"] != d["photo"]["id"] for p in t.photos),
                "请勿重复上传同一张照片",
            )
            t.photos = [*t.photos, d["photo"]]
        else:
            require(t.defect in DEFECTS and t.defect != "正常", "请先确认瑕疵")
            t.draft = d["draft"].strip()
            require(t.draft, "缺少申诉理由")
            if op == "submit":
                require(
                    {"面单", "商品"} <= {p["kind"] for p in t.photos},
                    "请补齐面单及损坏照片",
                )
                require(t.deadline > now(), "模拟申诉期已结束，请核验平台状态")
                t.receipt = market.submit(t)
                log(
                    s,
                    user,
                    "提交申诉",
                    t.id,
                    {"receipt": t.receipt, "evidence": [p["id"] for p in t.photos]},
                )
                t.appeal = "已提交"
                t.feedback = ""
            else:
                t.appeal = "待复核"
        return {"receipt": t.receipt}
    require(False, "操作未开放")


DEFECTS = {
    "正常": "",
    "包装破损": "The packaging was returned damaged.",
    "商品污损": "The item was returned with visible stains.",
    "使用痕迹": "The item shows signs of prior use.",
    "缺件": "The warehouse inspection confirmed missing components.",
    "商品损坏无法二次销售": "The returned item is damaged and cannot be resold.",
    "商品不符": "The returned item does not match the product sold in this order.",
    "功能损坏": "The item failed the warehouse functionality check.",
}


def appeal_templates(t):
    if not t.defect or t.defect == "正常":
        return {}
    reasons = {t.defect: DEFECTS[t.defect]}
    if t.defect == "包装破损":
        reasons["包装及商品损坏，无法二次销售"] = (
            "Both the packaging and the item were damaged on return. "
            "The item can no longer be sold."
        )
    if t.defect == "缺件":
        reasons["缺少充电线"] = (
            "The charging cable included in the original shipment was missing from the return."
        )
        reasons["缺少充电器"] = "The charger supplied with the product was missing from the returned package."
    if t.defect == "商品不符":
        reasons["退回非本店商品"] = (
            "The returned item differs from the original order and is not a product sold by our store."
        )
    return {
        name: f"Return {t.id}: {reason} Please review the return label and inspection photos and consider reimbursement for this loss."
        for name, reason in reasons.items()
    }


def template(t):
    require(t.defect in DEFECTS and t.defect != "正常", "请先确认瑕疵")
    return appeal_templates(t)[t.defect]


def execute(user, op, d, key):
    with transaction(True) as s:
        ref = "cmd:" + user + ":" + key
        old = s.get(Command, ref)
        payload = {"op": op, "d": d}
        if old:
            require(old.payload == payload, "请求号冲突")
            return old.result
        s.info["trace"] = key
        result = action(s, user, op, d)
        s.add(Command(id=ref, payload=payload, result=result))
        log(s, user, "确认 " + op, d.get("id", key), {"result": result})
        return result
