import os
from tempfile import TemporaryDirectory

import pytest
from sqlalchemy import create_engine

workspace = TemporaryDirectory()
os.environ.update(
    DATA_DIR=workspace.name,
    DATABASE_URL=f"sqlite:///{workspace.name}/init.db",
    REDIS_URL="",
    GEMINI_API_KEY="",
    STAFF_JSON='{"a":"alpha","b":"beta"}',
    HTTPS="",
    FEISHU_TOKEN="test",
    FEISHU_USERS='{"alice":"a"}',
)


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    import ops
    import store

    db = create_engine(f"sqlite:///{tmp_path}/test.db")
    monkeypatch.setattr(store, "engine", db)
    monkeypatch.setattr(ops, "engine", db)
    ops.init()
    yield
    db.dispose()
