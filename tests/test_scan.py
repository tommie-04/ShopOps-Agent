import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

import media
from main import app

TRACKING = "9300000000000000000001"


def test_damaged_label():
    image = Image.open("samples/RT100.png").convert("RGB")
    label = Image.new("RGB", (900, 380), "white")
    label.paste(image, (60, 40))
    draw = ImageDraw.Draw(label)
    draw.rectangle((100, 40, 530, 190), fill="white")
    draw.text((55, 270), "9300 0000 0000 0000 0000 01", fill="black",
              font=ImageFont.load_default(size=48))
    assert not media.decode(label)
    stream = io.BytesIO()
    label.save(stream, "PNG")
    client = TestClient(app, headers={"X-ShopOps": "1"})
    client.post("/api/login", json={"name": "a", "password": "alpha"}).raise_for_status()
    scan = client.post("/api/scan", files={"file": ("label.png", stream.getvalue(), "image/png")})
    assert scan.json()["source"] == "OCR"
    assert scan.json()["tracking"] == TRACKING
    match = client.get("/api/find", params={"q": TRACKING}).json()
    assert match["verified"] and match["returns"][0]["id"] == "RT100"


def test_barcode_skips_ocr(monkeypatch):
    monkeypatch.setattr(media, "printed_numbers", lambda image: pytest.fail("unexpected OCR"))
    result = media.scan_label(Image.open("samples/RT100.png"))
    assert result["source"] == "ZXing" and result["tracking"] == TRACKING


@pytest.mark.parametrize("codes, numbers, expected", [
    (["99999999999999999999"], {TRACKING}, "OCR"),
    ([TRACKING, "9300000000000000000002"], {TRACKING}, "manual"),
    ([], {TRACKING, "9300000000000000000002"}, "manual"),
    ([], {"99999999999999999999"}, "manual"),
    ([], set(), "manual"),
])
def test_fallback(monkeypatch, codes, numbers, expected):
    monkeypatch.setattr(media, "decode", lambda image: [{"text": code} for code in codes])
    monkeypatch.setattr(media, "printed_numbers", lambda image: numbers)
    result = media.scan_label(Image.new("RGB", (100, 100)))
    assert result["source"] == expected
    assert result["tracking"] == (TRACKING if expected == "OCR" else "")
