import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from nanobot.providers.base import LLMResponse, LLMUsage
from PIL import Image

import assistant
import budget
import media
from store import Conflict, GeminiSpend, transaction


def test_shared_budget(monkeypatch):
    monkeypatch.setattr(media, "KEY", "mock")
    monkeypatch.setattr(budget, "DAILY_LIMIT", budget.HOLD + 2_150_000)
    monkeypatch.setattr(budget, "day", lambda: "2026-01-01")

    async def chat(self, messages, **kwargs):
        assert kwargs["max_tokens"] == 1024
        return LLMResponse(content="ok", usage=LLMUsage.reported(
            input_tokens=3000, output_tokens=500, total_tokens=3500))

    monkeypatch.setattr(assistant.OpenAICompatProvider, "chat", chat)
    provider = assistant.WarehouseGemini(api_key="mock", default_model=assistant.MODEL)
    asyncio.run(provider.chat([]))
    with transaction() as s:
        assert s.get(GeminiSpend, "2026-01-01").nanodollars == 2_150_000

    def post(url, **kwargs):
        assert kwargs["json"]["generationConfig"]["maxOutputTokens"] == 1024
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "usageMetadata": {"promptTokenCount": 100, "totalTokenCount": 130,
                              "candidatesTokenCount": 20, "thoughtsTokenCount": 10},
            "candidates": [{"content": {"parts": [{"text": '{"observation":"ok"}'}]}}]})

    monkeypatch.setattr(media.httpx, "post", post)
    media.vision(Image.new("RGB", (100, 100)), "商品")
    with transaction() as s:
        assert s.get(GeminiSpend, "2026-01-01").nanodollars == 2_255_000
    assert "预算不足" in asyncio.run(provider.chat([])).content
    with pytest.raises(Conflict, match="预算不足"):
        media.vision(Image.new("RGB", (100, 100)), "商品")
    monkeypatch.setattr(budget, "day", lambda: "2026-01-02")
    assert budget.reserve(assistant.MODEL) == "2026-01-02"


def test_parallel_reservations():
    def call(_):
        try:
            budget.reserve(assistant.MODEL)
        except Conflict:
            return False
        return True

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(call, range(20))) == 15


def test_call_limit(monkeypatch):
    async def chat(self, messages, **kwargs):
        return LLMResponse(content="ok")

    monkeypatch.setattr(assistant.OpenAICompatProvider, "chat", chat)
    provider = assistant.WarehouseGemini(api_key="mock", default_model=assistant.MODEL)
    for _ in range(3):
        assert asyncio.run(provider.chat([])).content == "ok"
    assert "3 次" in asyncio.run(provider.chat([])).content
