import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from sqlalchemy import (
    JSON,
    BigInteger,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    select,
    update,
)
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.orm import mapped_column as col

load_dotenv()
DATA = Path(os.getenv("DATA_DIR", "var"))
DATA.mkdir(exist_ok=True, parents=True)
LA = ZoneInfo("America/Los_Angeles")


def now():
    return int(time.time())


def day(t=None):
    return datetime.fromtimestamp(t or now(), LA).date().isoformat()


def uid():
    return uuid.uuid4().hex[:16]


engine = create_engine(
    os.getenv("DATABASE_URL", "sqlite:///var/shop.db"), pool_pre_ping=True
)


class Base(DeclarativeBase):
    def data(self):
        return {c.name: getattr(self, c.name) for c in self.__table__.columns}


class GeminiSpend(Base):
    __tablename__ = "gemini_spend"
    date = col(String(10), primary_key=True)
    nanodollars = col(BigInteger, nullable=False)


class Settings(Base):
    __tablename__ = "settings"
    id = col(Integer, primary_key=True)
    wave = col(Integer, default=0)
    scanned = col(Integer, default=0)
    scanHours = col(Integer, default=24)
    dueHours = col(Integer, default=48)
    last = col(String(16), default="")
    offline = col(String(16), default="")
    synced = col(BigInteger, default=0)
    version = col(Integer, default=0)


class Stock(Base):
    __tablename__ = "stock"
    sku = col(String(64), primary_key=True)
    name = col(String(128))
    good = col(Integer, default=0)
    held = col(Integer, default=0)
    inspect = col(Integer, default=0)
    repair = col(Integer, default=0)
    scrap = col(Integer, default=0)
    low = col(Integer, default=15)
    version = col(Integer, default=0)


class Mapping(Base):
    __tablename__ = "sku_mapping"
    code = col(String(96), primary_key=True)
    sku = col(String(64))


class Parcel(Base):
    __tablename__ = "parcel"
    id = col(String(64), primary_key=True)
    shop = col(String(24))
    order = col(String(40))
    tracking = col(String(40), unique=True)
    raw = col(JSON)
    lines = col(JSON)
    note = col(String(256), default="")
    state = col(String(32))
    issue = col(String(128), default="")
    created = col(BigInteger, default=now)
    printed = col(BigInteger, default=0)
    shipped = col(BigInteger, default=0)
    scan = col(BigInteger, default=0)
    batch = col(String(40))
    version = col(Integer, default=0)


class Ticket(Base):
    __tablename__ = "return_ticket"
    id = col(String(64), primary_key=True)
    tracking = col(String(48), unique=True)
    shop = col(String(24))
    parcel = col(String(64))
    sku = col(String(64))
    qty = col(Integer)
    pending = col(Integer, default=0)
    repair = col(Integer, default=0)
    state = col(String(32), default="待收货")
    defect = col(String(128), default="")
    photos = col(JSON, default=list)
    draft = col(Text, default="")
    appeal = col(String(32), default="待准备")
    receipt = col(String(48), default="")
    deadline = col(BigInteger)
    feedback = col(String(256), default="")
    created = col(BigInteger, default=now)
    version = col(Integer, default=0)


class Event(Base):
    __tablename__ = "audit_event"
    id = col(Integer, primary_key=True)
    at = col(BigInteger, default=now)
    actor = col(String(48))
    kind = col(String(64))
    ref = col(String(128))
    sku = col(String(64), default="")
    detail = col(JSON)
    trace = col(String(64))


class Command(Base):
    __tablename__ = "command_receipt"
    id = col(String(128), primary_key=True)
    payload = col(JSON)
    result = col(JSON)


HISTORY_SECONDS = 90 * 86400
IDLE_SECONDS = 30 * 60


class Task(Base):
    __tablename__ = "agent_task"
    id = col(String(64), primary_key=True)
    actor = col(String(48))
    channel = col(String(16))
    question = col(Text)
    context = col(String(80))
    state = col(String(24), default="queued")
    answer = col(Text, default="")
    at = col(BigInteger, default=now)
    updated = col(BigInteger, default=now)
    tries = col(Integer, default=0)
    sent = col(Integer, default=0)


class Staff(Base):
    __tablename__ = "staff_preferences"
    id = col(String(48), primary_key=True)
    preference = col(String(256), default="")


@contextmanager
def transaction(write=False):
    with Session(engine, expire_on_commit=False) as s, s.begin():
        # One warehouse, two operators. Serialize short mutations, never hold this lock over network calls.
        if write:
            s.execute(
                update(Settings)
                .where(Settings.id == 1)
                .values(version=Settings.version + 1)
            )
        yield s


def log(s, actor, kind, ref, detail, sku="", trace=""):
    s.add(
        Event(
            actor=actor,
            kind=kind,
            ref=ref,
            detail=detail,
            sku=sku,
            trace=trace or s.info.get("trace", ""),
        )
    )


class Conflict(Exception):
    pass


def require(ok, msg):
    if not ok:
        raise Conflict(msg)


def item(s, cls, key):
    x = s.get(cls, key)
    require(x is not None, f"找不到记录 {key}")
    return x


def rows(s, cls):
    return s.scalars(select(cls)).all()


def recent_turns(s, task):
    previous = s.scalars(
        select(Task)
        .where(
            Task.actor == task.actor,
            Task.state == "done",
            Task.id != task.id,
            Task.at <= task.at,
            Task.at > task.at - HISTORY_SECONDS,
        )
        .order_by(Task.at.desc(), Task.id.desc())
        .limit(4)
    )
    turns = []
    last = task.at
    for turn in previous:
        if last - turn.at >= IDLE_SECONDS:
            break
        turns.append(turn)
        last = turn.at
    return reversed(turns)


def purge_history(timestamp):
    with transaction(True) as s:
        s.execute(
            delete(Task).where(
                Task.at <= timestamp - HISTORY_SECONDS,
                Task.state.in_(("done", "failed")),
            )
        )
