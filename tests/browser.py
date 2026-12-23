"""Read-only business smoke test against the local demo. Adds an assistant conversation."""

import os

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 940})
    page.set_default_timeout(9000)
    page.on("pageerror", lambda error: print("error", error))
    page.goto(os.getenv("SHOP_URL", "http://127.0.0.1:8712"))
    page.get_by_placeholder("员工账号").fill("tommie")
    page.get_by_placeholder("密码").fill(os.getenv("SHOP_PASSWORD", "demo-la-01"))
    page.get_by_text("登录工作台").click()
    page.get_by_text("仓库运行概览").wait_for()
    page.screenshot(path="var/home.png")
    n = page.locator(".bubble.mine").count()
    page.get_by_role("button", name="查库存", exact=True).click()
    page.wait_for_function(
        'n=>document.querySelectorAll(".bubble.mine").length>n', arg=n
    )
    page.wait_for_function(
        "Array.from(document.querySelectorAll('.bubble')).at(-1)?.innerText.includes('HP-BK')"
    )
    page.locator("nav").get_by_text("订单与发货").click()
    page.get_by_text("打印", exact=False).first.wait_for()
    page.locator("nav").get_by_text("库存与盘点").click()
    page.get_by_text("手动盘点").click()
    page.get_by_placeholder("唯一单据号").wait_for()
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("header .mobile").click()
    page.locator("nav").get_by_text("退货与申诉").click()
    page.get_by_text("9300000000000000000001").click()
    page.get_by_text("核验并打开退件").wait_for()
    page.screenshot(path="var/mobile.png")
    print("desktop + mobile + agent OK")
    browser.close()
