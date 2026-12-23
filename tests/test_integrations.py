import asyncio
import json

import httpx
import pytest
from fastapi import HTTPException
from PIL import Image

import assistant
import feishu
import media
from store import Task, now, rows, transaction, uid


def test_gemini_contract(monkeypatch):
    monkeypatch.setattr(media, "KEY", "mock-key")

    def send(url, **kwargs):
        assert url.endswith(":generateContent")
        assert (
            kwargs["json"]["contents"][0]["parts"][1]["inline_data"]["mime_type"]
            == "image/jpeg"
        )
        assert kwargs["json"]["generationConfig"]["responseSchema"]["required"] == [
            "observation"
        ]
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": json.dumps({"observation": "包装破损"})}]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(media.httpx, "post", send)
    assert media.vision(Image.new("RGB", (100, 100)), "商品") == "包装破损"


def test_guess_rejected():
    task = Task(actor="a", at=now(), id=uid(), context="", question="帮我查单")
    tool = assistant.ShopTool("lookup", task, [])
    result = asyncio.run(tool.execute(code="TT810000"))
    assert "不在当前输入" in result and "LA-01" not in result


def test_feishu_deny():
    with pytest.raises(HTTPException):
        asyncio.run(feishu.ingest({"token": "bad"}))
    with transaction() as s:
        assert not rows(s, Task)
