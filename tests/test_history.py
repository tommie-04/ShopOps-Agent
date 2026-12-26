import asyncio

import assistant
from store import HISTORY_SECONDS, Task, purge_history, rows, transaction


def test_prompt_history(monkeypatch):
    current = Task(id="new", actor="a", at=10000, question="同步订单", context="")
    with transaction(True) as s:
        for i in range(5):
            s.add(Task(id=str(i), actor="a", channel="feishu", state="done",
                       at=9950+i, question=f"q{i}", answer=f"a{i}"))
        s.add(Task(id="other", actor="b", at=9999, state="done", question="private"))
        s.add(Task(id="failed", actor="a", at=9999, state="failed", question="failed"))
    captured = []
    original = assistant.Local.chat

    async def capture(self, messages, **kwargs):
        if not captured:
            captured.extend(m["content"] for m in messages)
        return await original(self, messages, **kwargs)

    monkeypatch.setattr(assistant.Local, "chat", capture)
    asyncio.run(assistant.run(current))
    assert captured[1:-1] == ["q1", "a1", "q2", "a2", "q3", "a3", "q4", "a4"]
    current.at = 9954 + 1800
    captured.clear()
    asyncio.run(assistant.run(current))
    assert len(captured) == 2


def test_expiration():
    with transaction(True) as s:
        for state in ("done", "failed", "queued", "running"):
            s.add(Task(id=state, state=state, at=100))
        s.add(Task(id="recent", state="done", at=101))
    purge_history(100 + HISTORY_SECONDS)
    with transaction() as s:
        assert {t.id for t in rows(s, Task)} == {"recent", "queued", "running"}
