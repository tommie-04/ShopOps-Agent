import base64
import io
import json
import re
from functools import lru_cache

import httpx
import numpy as np
from rapidocr_onnxruntime import RapidOCR
import zxingcpp
from openpyxl import Workbook, load_workbook
from PIL import Image, ImageOps, UnidentifiedImageError
from reportlab.graphics.barcode.code128 import Code128
from reportlab.pdfgen.canvas import Canvas

from assistant import KEY, MODEL
from budget import OUTPUT_LIMIT, reserve, settle
from ops import lookup
from store import Conflict, require, transaction


def photo(content):
    require(len(content) <= 8_000_000, "图片最大 8 MB")
    try:
        im = Image.open(io.BytesIO(content))
        require(im.width * im.height < 20000000, "请压缩照片")
        im = ImageOps.exif_transpose(im).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as e:
        raise Conflict("请上传有效图片") from e
    im.thumbnail((2000, 2000))
    return im


def decode(im):
    results = zxingcpp.read_barcodes(im)
    return [
        {
            "text": r.text,
            "box": [[p.x, p.y] for p in [r.position.top_left, r.position.bottom_right]],
        }
        for r in results
    ]


@lru_cache(maxsize=1)
def ocr_engine():
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def printed_numbers(im):
    lines, _ = ocr_engine()(np.asarray(im))
    numbers = set()
    for _, text, score in lines or []:
        number = re.sub(r"[\s-]", "", text)
        if score >= 0.90 and re.fullmatch(r"[0-9]{10,30}", number):
            numbers.add(number)
    return numbers


def matched_returns(numbers):
    with transaction() as s:
        matches = set()
        for number in numbers:
            if not number or len(number) > 64:
                continue
            result = lookup(s, number)
            if result["verified"] and result["returns"][0]["tracking"] == number:
                matches.add(number)
        return matches


def scan_label(im):
    codes = decode(im)
    barcode_matches = matched_returns([code["text"] for code in codes])
    if len(codes) == 1 and barcode_matches:
        return {"codes": codes, "size": im.size, "tracking": codes[0]["text"], "source": "ZXing"}

    candidates = matched_returns(printed_numbers(im))
    # Do not select one package when the photo contains conflicting return numbers.
    if len(candidates) == 1 and len(candidates | barcode_matches) == 1:
        return {"codes": codes, "size": im.size, "tracking": candidates.pop(), "source": "OCR"}
    return {"codes": codes, "size": im.size, "tracking": "", "source": "manual"}


def vision(im, kind):
    require(KEY, "未配置 Gemini，请人工核验")
    prompt = (
        "读取图片中的完整运单号，禁止补全，模糊则返回空字符串"
        if kind == "面单"
        else "描述商品或包装可见瑕疵，无法判断则留空，不推测功能或缺件"
    )
    buf = io.BytesIO()
    im.save(buf, "JPEG")
    parts = [
        {"text": prompt},
        {
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": base64.b64encode(buf.getvalue()).decode(),
            }
        },
    ]
    date = reserve(MODEL)
    r = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        headers={"x-goog-api-key": KEY},
        json={
            "contents": [{"parts": parts}],
            "generationConfig": {
                "maxOutputTokens": OUTPUT_LIMIT,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {"observation": {"type": "STRING"}},
                    "required": ["observation"],
                },
            },
        },
        timeout=35,
    )
    r.raise_for_status()
    body = r.json()
    if usage := body.get("usageMetadata"):
        settle(date, usage["promptTokenCount"], usage["totalTokenCount"],
               usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0))
    return json.loads(body["candidates"][0]["content"]["parts"][0]["text"])[
        "observation"
    ][:500]


def labels(packages, preview=False):
    out = io.BytesIO()
    c = Canvas(out, pagesize=(288, 432))
    for p in packages:
        c.setFont("Helvetica-Bold", 19)
        c.drawString(16, 393, "LA   /   MOCK LABEL")
        c.setFont("Helvetica", 12)
        c.drawString(16, 350, p.shop + "    " + p.order)
        c.drawString(16, 325, p.id)
        if preview:
            c.drawString(16, 293, "MORNING SNAPSHOT - PREVIEW ONLY")
        c.drawString(16, 264, "DEMO ONLY - NOT FOR MAILING")
        Code128(p.tracking, barHeight=64, barWidth=1.35).drawOn(c, 18, 110)
        c.drawCentredString(144, 87, p.tracking)
        c.showPage()
    c.save()
    return out.getvalue()


def sheet(content):
    import zipfile

    require(len(content) < 3000000, "文件过大")
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            require(sum(x.file_size for x in z.infolist()) < 16000000, "文件过大")
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        rows = wb.active.iter_rows(values_only=True, max_row=1002, max_col=3)
        require(tuple(next(rows)) == ("sku", "name", "qty"), "表头应为 sku、name、qty")
        return [
            {"sku": str(a), "name": str(b or ""), "qty": c}
            for a, b, c in rows
            if a is not None
        ]
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise Conflict("Excel 格式异常") from e


def excel(tables):
    out = io.BytesIO()
    wb = Workbook()
    wb.remove(wb.active)
    for title, rows in tables.items():
        ws = wb.create_sheet(title)
        if rows:
            ws.append(list(rows[0]))
        for row in rows:
            ws.append(
                [
                    ("'" + x if x.startswith(("=", "+", "-", "@")) else x)
                    if isinstance(x, str)
                    else json.dumps(x, ensure_ascii=False)
                    if isinstance(x, (list, dict))
                    else x
                    for x in row.values()
                ]
            )
    wb.save(out)
    return out.getvalue()
