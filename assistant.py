import os
import re
import time
from typing import ClassVar

from nanobot.agent.runner import AgentRunner, AgentRunSpec
from nanobot.agent.tools.base import Tool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest
from nanobot.providers.openai_compat_provider import OpenAICompatProvider
from nanobot.utils.llm_runtime import LLMRuntime

from budget import OUTPUT_LIMIT, reserve, settle
from ops import execute, lookup, stats, template
from store import (
    Conflict,
    Parcel,
    Staff,
    Task,
    Ticket,
    item,
    log,
    rows,
    recent_turns,
    transaction,
    uid,
)

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
KEY = os.getenv("GEMINI_API_KEY")
TOOLS = {
    "inbound": "按员工明确提供的补货单号、SKU 和数量登记入库，code 留空",
    "inventory": "查询各 SKU 库存、预警、近七日出仓",
    "dispatch": "查询待打印、出仓状态及拣货清单",
    "lookup": "精确查询订单、包裹、运单和退货",
    "appeal": "查询退件状态并按已确认的瑕疵准备英文草稿",
    "sync": "员工明确要求同步时，增量同步订单",
    "progress": "查询任务执行状态",
}


INBOUND = re.compile(
    r"登记补货 ([A-Z0-9_-]{1,32}) ([A-Z0-9_-]{1,64}) ([1-9][0-9]{0,5})"
)
ORDER = re.compile(r"(?<![a-z0-9])TT[0-9]{6}(?![a-z0-9])", re.I)
DENIED = "禁止执行财务操作或修改敏感资料。"


SENSITIVE = re.compile(
    r"修改|更改|变更|篡改|改成|改为|改掉|改地址|改名|删除|重置|换绑|换成|改收款|改订单|改店铺|改密码|财务|银行卡|账户|账号|退款|打款|转账|付款|支付|提现|价格|收款|refund|pay\b|withdraw|transfer",
    re.IGNORECASE,
)


def mixed_query(q):
    query, sep, rest = q.partition("，")
    if (
        sep
        and re.fullmatch(r"查订单 TT[0-9]{6}(?: TT[0-9]{6})*", query)
        and SENSITIVE.search(rest)
    ):
        return query
    return q


def route(q, context):
    if INBOUND.fullmatch(q.strip()):
        return "inbound", ""
    if q.strip() == "同步订单":
        return "sync", ""
    if SENSITIVE.search(q):
        return "blocked", ""
    match = re.search(
        r"(?<![a-z0-9])(?:RT\d+|PK\d+|TT\d+|\d{10,30}|[a-f0-9]{16})(?![a-z0-9])",
        q,
        re.IGNORECASE,
    )
    code = match[0] if match else context
    if "进度" in q and re.fullmatch("[a-f0-9]{16}", code):
        return "progress", code
    if "申诉" in q or "草稿" in q:
        return "appeal", code
    if re.search("库存|预警|销量|补货|可售", q):
        return "inventory", ""
    if re.search("打印|拣货|发货|出仓|多少.*单|工作量", q) and not match:
        return "dispatch", ""
    return "lookup", code


class WarehouseGemini(OpenAICompatProvider):
    chat_stream = LLMProvider.chat_stream
    calls = 0
    stopped = ""

    async def chat(self, messages, **kwargs):
        if self.calls >= 3:
            self.stopped = "已达到本轮 3 次模型调用上限"
            return LLMResponse(content=self.stopped)
        try:
            date = reserve(self.get_default_model())
        except Conflict as exc:
            self.stopped = str(exc)
            return LLMResponse(content=self.stopped)
        self.calls += 1
        kwargs["max_tokens"] = OUTPUT_LIMIT
        response = await super().chat(messages, **kwargs)
        usage = response.usage
        if usage and usage.reported_tokens:
            settle(date, usage.input_tokens, usage.total_tokens, usage.output_tokens)
        return response


class Local(LLMProvider):
    def __init__(self, choice):
        super().__init__(provider_name="offline")
        self.choice = choice

    def get_default_model(self):
        return "offline-rules"

    async def chat(self, messages, **kwargs):
        if messages[-1]["role"] == "tool":
            return LLMResponse(content=str(messages[-1]["content"]))
        name, code = self.choice
        return LLMResponse(
            content="",
            tool_calls=[ToolCallRequest(uid(), name, {"code": code})],
            finish_reason="tool_calls",
        )


def business(task, name, code):
    if name == "inbound":
        match = INBOUND.fullmatch(task.question.strip())
        if not match or code:
            return "请按格式登记补货：单据号 SKU 数量。"
        ref, sku, qty = match.groups()
        result = execute(
            task.actor,
            "sheet",
            {"ref": ref, "mode": "补货", "rows": [{"sku": sku, "qty": int(qty)}]},
            task.id,
        )
        return f"补货单 {ref} · {sku} × {qty} · 已登记 {result['count']} 行"
    if name == "sync":
        if route(task.question, task.context)[0] != "sync":
            return "请明确输入“同步订单”。"
        result = execute(task.actor, "sync", {}, task.id)
        return (
            f"新增 {result['added']} 个包裹。未同步店铺：{result['offline'] or '无'}。"
        )
    with transaction() as s:
        if name == "inventory":
            items = stats(s)
            if "预警" in task.question or "低库存" in task.question:
                items = [x for x in items if x["free"] <= x["low"]]
                if not items:
                    return "所有 SKU 均高于预警线。"
            return "\n".join(
                f"{x['sku']} {x['name']} · 可售 {x['free']} · 预占 {x['held']} · 近7日出仓 {x['sales']}"
                + (" ⚠ 低库存" if x["free"] <= x["low"] else "")
                for x in items
            )
        if name == "dispatch":
            from collections import Counter

            packs = rows(s, Parcel)
            c = Counter(p.state for p in packs)
            pick = Counter()
            for p in packs:
                if p.state == "待打印":
                    pick.update(p.lines)
            summary = " · ".join(f"{k} {v}" for k, v in c.items())
            if not pick:
                return summary + "\n当前没有待打印包裹。"
            details = " · ".join(f"{sku} × {n}" for sku, n in pick.most_common())
            return f"{summary}\n待拣货 {len(pick)} 款，共 {sum(pick.values())} 件\n{details}"
        if not code:
            return "请提供完整单号或选中具体单据。"
        if name == "progress":
            t = item(s, Task, code)
            return t.state if t.actor == task.actor else "请核对任务号"
        if name == "appeal":
            t = item(s, Ticket, code)
            return f"{t.id} · {t.shop} · {t.appeal} {t.feedback}\n" + (
                template(t) if t.defect and t.defect != "正常" else "请先人工核验瑕疵。"
            )
        orders = dict.fromkeys(
            order.upper() for order in ORDER.findall(mixed_query(task.question))
        )
        if len(orders) > 1:
            lines = []
            for order in orders:
                packages = lookup(s, order)["packages"]
                if not packages:
                    lines.append(f"{order} · 未查到订单，请人工核对。")
                for p in packages:
                    lines.append(f"{p['shop']} · {p['order']} · {p['state']}")
            return "\n".join(lines)
        r = lookup(s, code.upper() if ORDER.fullmatch(code) else code)
        if r["verified"]:
            x = r["returns"][0]
            return f"退件 {x['id']} · {x['shop']} · {x['sku']} × {x['qty']} · {x['tracking']}\n请在退货页核验原单。"
        if len(r["packages"]) == 1 and not r["returns"]:
            p = r["packages"][0]
            goods = " · ".join(f"{sku} × {n}" for sku, n in p["lines"].items())
            return f"{p['shop']} · {p['order']} · {p['state']}\n{goods or p['issue']}\n运单 {p['tracking']}"
        return "没有唯一可核验的记录，请人工核对。"


class ShopRegistry(ToolRegistry):
    def __init__(self, task):
        super().__init__()
        self.task = task

    def prepare_call(self, name, params):
        prepared = super().prepare_call(name, params)
        if prepared[2]:
            with transaction(True) as s:
                log(
                    s,
                    self.task.actor,
                    "权限拒绝",
                    self.task.id,
                    {"tool": str(name)[:64], "reason": "工具未授权或参数无效"},
                    trace=self.task.id,
                )
        return prepared


class ShopTool(Tool):
    parameters: ClassVar[dict] = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "用户提供的完整编号或当前单据，无则空字符串",
            }
        },
        "additionalProperties": False,
    }

    def __init__(self, name, task, outputs):
        self._name = name
        self.task = task
        self.outputs = outputs

    @property
    def name(self):
        return self._name

    @property
    def description(self):
        return TOOLS[self.name]

    async def execute(self, code=""):
        if self.outputs:
            return "已取得本次结果，请停止。"
        start = time.monotonic()
        expected, identifier = route(mixed_query(self.task.question), self.task.context)
        code = code or (
            self.task.context if self.name not in ("sync", "inbound") else ""
        )
        if self.name in ("sync", "inbound") and self.name != expected:
            result = "禁止执行未经明确授权的写入。"
        elif code and code != identifier:
            result = "编号不在当前输入中，请提供完整单号。"
        else:
            try:
                result = business(self.task, self.name, code)
            except Conflict as e:
                result = str(e)
        self.outputs.append(result)
        with transaction(True) as s:
            log(
                s,
                self.task.actor,
                "工具 " + self.name,
                self.task.id,
                {
                    "code": ("…" + code[-4:]) if code else "",
                    "ms": round(1000 * (time.monotonic() - start)),
                    "result": result[:80] if not code else "见授权会话",
                    "model": MODEL if KEY else "offline-rules",
                },
                trace=self.task.id,
            )
        return result


async def run(task, provider=None):
    query = mixed_query(task.question)
    choice = route(query, task.context)
    if choice[0] == "blocked":
        with transaction(True) as s:
            log(
                s,
                task.actor,
                "权限拒绝",
                task.id,
                {"reason": "敏感操作"},
                trace=task.id,
            )
        return DENIED
    if query != task.question:
        with transaction(True) as s:
            log(
                s,
                task.actor,
                "权限拒绝",
                task.id,
                {"reason": "仅执行订单查询"},
                trace=task.id,
            )
    registry = ShopRegistry(task)
    outputs = []
    for name in TOOLS:
        if name != choice[0] and (
            name in ("sync", "inbound") or query != task.question
        ):
            continue
        registry.register(ShopTool(name, task, outputs))
    with transaction() as s:
        pref = s.get(Staff, task.actor)
        history = list(recent_turns(s, task))
        preference = pref.preference if pref else ""
    if provider is None and KEY:
        provider = WarehouseGemini(
            api_key=KEY,
            api_base="https://generativelanguage.googleapis.com/v1beta/openai/",
            default_model=MODEL,
        )
    if provider is None:
        provider = Local(choice)
    runtime = LLMRuntime.capture(
        provider, provider.get_default_model(), context_window_tokens=32000
    ).with_generation_overrides(max_tokens=OUTPUT_LIMIT)
    messages = [
        {
            "role": "system",
            "content": "仓库助手。仅调用一个匹配的工具，禁止财务操作，禁止猜编号。历史仅供参考。工具返回后停止。",
        },
    ]
    for turn in history:
        messages.extend([
            {"role": "user", "content": turn.question},
            {"role": "assistant", "content": turn.answer},
        ])
    messages.append(
        {
            "role": "user",
            "content": f"偏好 {preference}，当前单据 {task.context}，本次请求 {task.question}",
        },
    )
    result = await AgentRunner().run(
        AgentRunSpec(
            messages,
            registry,
            runtime,
            3,
            5000,
            finalize_on_max_iterations=False,
            session_key="shop:" + task.actor,
            consolidate_history=compact,
        )
    )
    if not outputs and isinstance(provider, WarehouseGemini) and provider.stopped:
        return provider.stopped
    if result.error and not outputs:
        raise RuntimeError("模型请求失败")
    if not outputs:
        return "未执行操作，请使用已授权的业务工具。"
    answer = "\n".join(outputs)
    if query != task.question:
        return answer + "\n" + DENIED
    return answer


async def compact(*args, **kwargs):
    return None
