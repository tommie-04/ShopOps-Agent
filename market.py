"""Synthetic Seller Center and USPS fixtures. No live mutations."""

shops = [f"LA-{n:02}" for n in range(1, 17)]
catalog = [
    ("HP-BK", "耳机 · 曜石黑", 160),
    ("HP-WH", "耳机 · 云白", 92),
    ("HP-BL", "耳机 · 海蓝", 74),
    ("CASE-P", "收纳包 · 珊瑚粉", 12),
    ("CASE-G", "收纳包 · 灰绿", 66),
    ("CABLE-C", "充电线 · USB-C", 48),
    ("PAD-BK", "耳罩 · 黑色", 13),
    ("MINI-W", "迷你音箱 · 白色", 39),
]


def code(shop, i):
    return f"{shop}/" + (
        f"B{i:03}" if shops.index(shop) % 2 else catalog[i][0].replace("-", "_")
    )


def package(n):
    shop = shops[n % len(shops)]
    i = n % len(catalog)
    raw = {code(shop, i): 2 if n % 7 == 0 else 1}
    if n % 11 == 0:
        raw[code(shop, (i + 1) % 8)] = 1
    if n == 23:
        raw = {shop + "/NEW_BK": 1}
    return {
        "id": f"PK{10000 + n}",
        "shop": shop,
        "order": f"TT{810000 + n}",
        "tracking": str(9400000000000000000000 + n),
        "raw": raw,
        "note": "请核对包装颜色" if n in (3, 14) else "",
    }


def orders(wave):
    for n in range(36 + wave * 18):
        yield package(n), wave > 0 and n == 1


def returns():
    for i, shop in enumerate(shops):
        yield {
            "id": f"RT{100 + i}",
            "tracking": str(9300000000000000000001 + i),
            "shop": shop,
            "parcel": f"HIST-{9000 + i}",
            "sku": catalog[i % 8][0],
            "qty": 2 if i == 0 else 1,
        }


def candidates(tracking):
    return [x for x in returns() if x["tracking"] == tracking]


def submit(ticket):
    return "MOCK-" + ticket.id + "-" + str(ticket.version)


def status(ticket):
    if ticket.appeal == "已提交":
        return "处理中", "已收到证据"
    if ticket.appeal == "处理中":
        if ticket.id == "RT102" and len(ticket.photos) < 3:
            return "待补证", "请提供包装破损近照"
        if ticket.id == "RT103":
            return "失败", "证据不足，请核对平台复核入口"
        return "成功", "平台已支持本次申诉"
    return ticket.appeal, ticket.feedback
