import {
  useState,
  useEffect,
  useRef,
  createContext,
  useContext,
  ReactNode,
} from "react";
import { createRoot } from "react-dom/client";
import {
  Boxes,
  Package,
  Truck,
  RotateCcw,
  Layers,
  Activity,
  SlidersHorizontal,
  Sparkles,
  PanelRight,
  RefreshCw,
  FileDown,
  ArrowUp,
  Menu,
  X,
  LayoutDashboard,
  ChevronRight,
  Search,
  ScanBarcode,
  LogOut,
  CheckCircle2,
  Camera,
  Printer,
  TriangleAlert,
  ChartNoAxesCombined,
} from "lucide-react";
import "./style.css";
type Row = Record<string, any>;
const sections = [
  "工作概览",
  "订单与发货",
  "库存与盘点",
  "退货与申诉",
  "集中翻新",
  "执行记录",
  "系统设置",
  "AI 助手",
];
const icons = [
  LayoutDashboard,
  Truck,
  Boxes,
  RotateCcw,
  Layers,
  Activity,
  SlidersHorizontal,
  Sparkles,
];
const C = createContext<any>(null);
const useApp = () => useContext(C);
const stamp = (n: number) =>
  n
    ? new Date(n * 1000).toLocaleString("zh-CN", {
        timeZone: "America/Los_Angeles",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
const lines = (p: Row) =>
  Object.entries(Object.keys(p.lines).length ? p.lines : p.raw)
    .map(([k, n]) => k + " × " + n)
    .join(" + ");
const version = (x: Row) => ({ id: x.id, version: x.version });
const uuid = () => crypto.randomUUID();
async function api(path: string, body?: any) {
  const form = body instanceof FormData;
  const r = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: {
            "X-ShopOps": "1",
            ...(!form ? { "Content-Type": "application/json" } : {}),
          },
          body: form ? body : JSON.stringify(body),
        }
      : {},
  );
  if (!r.ok) {
    let err = await r.json().catch(() => ({}));
    throw Error(
      typeof err.detail === "string" ? err.detail : "请求失败 · " + r.status,
    );
  }
  return r.json();
}
function form(file: File, props: Row = {}) {
  const data = new FormData();
  data.append("file", file);
  for (const k in props) data.append(k, props[k]);
  return data;
}
function Chip({ v }: { v: string }) {
  const kind = /异常|低库存|待补证|拦截|需核对|失败|缺货|漏确认|超时/.test(v)
    ? "warn"
    : /已出仓|完成|成功|done|已揽收|正常/.test(v)
      ? "good"
      : "";
  return <span className={"chip " + kind}>{v}</span>;
}
function Table({ heads, children }: { heads: string; children: ReactNode }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {heads.split("|").map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {children}
          {Array.isArray(children) && !children.length && (
            <tr>
              <td colSpan={20}>暂无记录</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
function Brand() {
  return (
    <b className="brand">
      <Boxes size={29} />
      ShopOps
    </b>
  );
}
function Login({ load }) {
  return (
    <main className="login">
      <form
        className="card"
        onSubmit={async (e) => {
          e.preventDefault();
          await api("login", Object.fromEntries(new FormData(e.currentTarget)));
          load();
        }}
      >
        <Brand />
        <h2>洛杉矶仓库</h2>
        <p>登录多店铺运营工作台</p>
        <input
          name="name"
          placeholder="员工账号"
          autoComplete="username"
          required
        />
        <input
          name="password"
          type="password"
          placeholder="密码"
          autoComplete="current-password"
          required
        />
        <button className="primary">登录工作台</button>
        <small>内部工作台 · 模拟业务环境</small>
      </form>
    </main>
  );
}
function App() {
  const [s, set] = useState<any>(),
    [page, go] = useState(0),
    [context, select] = useState(""),
    [open, toggle] = useState(innerWidth >= 1200),
    [menu, nav] = useState(false),
    [msg, notify] = useState("");
  const rev = useRef(0);
  async function load() {
    const n = ++rev.current;
    try {
      const data = await api("state");
      if (n === rev.current) set(data);
    } catch (e) {
      if (e.message === "请先登录") set(null);
      else notify(e.message);
    }
  }
  useEffect(() => {
    load();
    const error = (e: PromiseRejectionEvent) => {
      notify(e.reason.message);
      e.preventDefault();
    };
    window.addEventListener("unhandledrejection", error);
    return () => window.removeEventListener("unhandledrejection", error);
  }, []);
  useEffect(() => {
    if (!s?.user) return;
    const es = new EventSource("/api/events");
    es.onmessage = load;
    return () => es.close();
  }, [s?.user]);
  useEffect(() => {
    if (msg) {
      const t = setTimeout(() => notify(""), 4000);
      return () => clearTimeout(t);
    }
  }, [msg]);
  const act = async (op: string, d: Row = {}, label = "已保存") => {
    const key = uuid();
    const r = await api("action/" + op, { ...d, key });
    await load();
    notify(
      op === "sync" || op === "simulate"
        ? "新增 " +
            r.added +
            " 个包裹" +
            (r.offline ? " · " + r.offline + " 同步失败" : "")
        : label,
    );
    return { ...r, key };
  };
  function jump(i: number, id = "") {
    go(i);
    select(id);
    nav(false);
    if (innerWidth < 1200) toggle(false);
    document.querySelector(".body")?.scrollTo(0, 0);
  }
  const views = [
      Home,
      Orders,
      Inventory,
      Returns,
      Repair,
      Audit,
      Settings,
      Chat,
    ],
    View = views[page];
  const toast = msg && (
    <div className="toast" onClick={() => notify("")}>
      {msg}
    </div>
  );
  if (!s)
    return (
      <>
        {s === null && <Login load={load} />}
        {toast}
      </>
    );
  return (
    <C.Provider value={{ s, load, act, context, select, jump, notify }}>
      <div className="shell">
        <nav className={menu ? "show" : ""}>
          <Brand />
          <button className="mobile" onClick={() => nav(false)}>
            <X />
          </button>
          <div className="warehouse">
            LA · 洛杉矶仓库<small>{s.shops.length} 家 TikTok Shop</small>
          </div>
          {sections.map((title, i) => {
            const Icon = icons[i];
            return (
              <button
                key={title}
                className={page === i ? "active" : ""}
                onClick={() => jump(i, i === 7 ? context : "")}
              >
                <Icon />
                {title}
              </button>
            );
          })}
          <div className="user">
            <b>{s.user[0].toUpperCase()}</b>
            {s.user}
            <button
              title="退出"
              onClick={async () => {
                await api("logout", {});
                jump(0);
                load();
              }}
            >
              <LogOut />
            </button>
          </div>
        </nav>
        <main>
          <header>
            <button className="mobile" onClick={() => nav(true)}>
              <Menu />
            </button>
            <strong>{sections[page]}</strong>
            <span className="chip good">演示仓</span>
            <span className="push" />
            <small className="desktop">洛杉矶 · {s.day}</small>
            <a href="/api/export" title="导出 Excel">
              <FileDown />
            </a>
            <button onClick={() => toggle(!open)} title="切换助手">
              <PanelRight />
            </button>
          </header>
          <div className="workspace">
            <section className="body">
              <View />
            </section>
            {open && page !== 7 && (
              <aside>
                <Chat close={() => toggle(false)} />
              </aside>
            )}
          </div>
        </main>
        {toast}
      </div>
    </C.Provider>
  );
}
function Chat({ close = undefined }) {
  const { s, context, select, load, jump } = useApp();
  const [q, type] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView();
  }, [s.tasks.at(-1)?.answer, s.tasks.length]);
  async function send(question) {
    if (!question.trim()) return;
    await api("chat", { question, context: s.tasks.some(t => t.id === context) ? "" : context });
    type("");
    await load();
  }
  return (
    <div className="chat">
      <div className="bar">
        <Sparkles />
        <b>仓库助手</b>
        <span className="push" />
        {close && (
          <button onClick={close}>
            <X />
          </button>
        )}
      </div>
      <small>Nanobot · {s.gemini ? "Gemini 3.5 Flash-Lite" : "本地工具"}</small>
      {context && !s.tasks.some(t => t.id === context) && (
        <button onClick={() => select("")}>
          当前单据 {context} <X />
        </button>
      )}
      <div className="thread">
        {!s.tasks.length && (
          <>
            <h3>需要查点什么？</h3>
            <p>跨店查单：查订单 TT810000 TT810015。补货请按“登记补货 单据号 SKU 数量”发送。</p>
          </>
        )}
        {s.tasks.map((t) => (
          <div key={t.id}>
            <div className="bubble mine">{t.question}</div>
            <div className="bubble">
              {t.answer || (t.state === "queued" ? "等待执行…" : "查询中…")}
            </div>
            <button className="traceLink" onClick={() => jump(5, t.id)}>
              <Activity /> {stamp(t.at)} · 执行轨迹 <ChevronRight />
            </button>
          </div>
        ))}
        <div ref={end} />
      </div>
      <div className="bar">
        {["查库存", "拣货清单", "库存预警"].map((x) => (
          <button key={x} onClick={() => send(x)}>
            {x}
          </button>
        ))}
      </div>
      <form
        className="compose"
        onSubmit={(e) => {
          e.preventDefault();
          send(q);
        }}
      >
        <input
          value={q}
          onChange={(e) => type(e.target.value)}
          placeholder="输入单号或询问助手"
          maxLength={500}
        />
        <button className="primary">
          <ArrowUp />
        </button>
      </form>
    </div>
  );
}
function Home() {
  const [bySku, setBySku] = useState(false);
  const { s, jump, act } = useApp(),
    packs = s.packages,
    wait = packs.filter((p) => p.state === "待打印"),
    exceptions = packs.filter((p) => p.issue);
  const low = s.stock.filter((x) => x.free <= x.low);
  const stats = [
    ["待打印包裹", wait.length, Printer, 1],
    ["待确认出仓", packs.filter((p) => p.state === "已打印").length, Truck, 1],
    ["待质检件数", s.stock.reduce((n, x) => n + x.inspect, 0), RotateCcw, 3],
    ["库存预警", low.length, TriangleAlert, 2],
  ];
  const today = packs.filter((p) => p.today && p.state !== "已取消");
  const units = (items) =>
    items.reduce(
      (n, p) => n + Object.values<number>(p.raw).reduce((a, b) => a + b, 0),
      0,
    );
  const picks = s.stock.map(({sku}) => wait.reduce((n, p) => n + (p.lines[sku] || 0), 0));
  const counts = s.shops.map((shop) =>
    packs
      .filter((p) => p.today && p.shop === shop && p.state !== "已取消")
      .reduce(
        (n, p) => n + Object.values<number>(p.raw).reduce((a, b) => a + b, 0),
        0,
      ),
  );
  return (
    <>
      <div className="bar title">
        <div>
          <h1>仓库运行概览</h1>
          <p>每日 09:30 自动同步 · 最近更新 {stamp(s.settings.synced)}</p>
        </div>
        <span className="push" />
        <button className="primary" onClick={() => act("sync")}>
          <RefreshCw />
          同步新订单
        </button>
      </div>
      {s.settings.offline && (
        <p className="warning">
          {s.settings.offline} 模拟离线，请恢复后重新同步。
        </p>
      )}
      <div className="metrics">
        {stats.map(([title, n, I, i]) => (
          <button key={title} onClick={() => jump(i)}>
            <span>
              {title}
              <I />
            </span>
            <strong>{n}</strong>
            <small>
              查看明细 <ChevronRight />
            </small>
          </button>
        ))}
      </div>
      <div className="card">
        <div className="bar">
          <div className="segment">
            <button aria-pressed={!bySku} onClick={() => setBySku(false)}>各店商品件数</button>
            <button aria-pressed={bySku} onClick={() => setBySku(true)}>按 SKU 拣货</button>
          </div>
          <span className="push" />
          <small>
            今日 {new Set(today.map((p) => p.shop + p.order)).size} 单 ·{" "}
            {today.length} 包裹 · {units(today)} 件 · 出仓{" "}
            {units(packs.filter((p) => p.outToday))} 件
          </small>
        </div>
        <div className="bars">
          {(bySku ? picks : counts).map((n, i) => (
            <div key={i}>
              <b>{n}</b>
              <i
                style={{
                  height: Math.max(2, (100 * n) / Math.max(...(bySku ? picks : counts), 1)),
                }}
              />
              <small>{bySku ? s.stock[i].sku : s.shops[i].slice(-2)}</small>
            </div>
          ))}
        </div>
      </div>
      <div className="card">
        <div className="bar">
          <h3>需要处理</h3>
          <span className="push" />
          <button onClick={() => jump(1)}>
            前往发货 <ChevronRight />
          </button>
        </div>
        {packs
          .filter((p) => ["超时未扫", "漏确认"].includes(logistics(p, s)))
          .map((p) => (
            <button className="todo" key={p.id} onClick={() => jump(1, p.id)}>
              <Chip v={logistics(p, s)} />
              {p.id} · {p.shop}
              <small>查看交接记录</small>
            </button>
          ))}
        {exceptions.map((p) => (
          <button className="todo" key={p.id} onClick={() => jump(1, p.id)}>
            <Chip v="需核对" />
            {p.shop} · {p.order}
            <small>{p.issue}</small>
            <ChevronRight />
          </button>
        ))}
        {low.map((x) => (
          <button className="todo" key={x.sku} onClick={() => jump(2)}>
            <Chip v="低库存" />
            {x.name}
            <small>可售 {x.free} 件</small>
            <ChevronRight />
          </button>
        ))}
        {s.tickets
          .filter(
            (t) =>
              t.defect && t.defect !== "正常" && !["成功"].includes(t.appeal),
          )
          .map((t) => (
            <button className="todo" key={t.id} onClick={() => jump(3, t.id)}>
              <Chip v={t.appeal} />
              {t.id} · {t.defect}
              <small>{due(s, t)}</small>
              <ChevronRight />
            </button>
          ))}
      </div>
      <div className="bar">
        <button onClick={() => act("simulate", { event: "afternoon" })}>
          模拟下午增量
        </button>
        <button onClick={() => act("simulate", { event: "usps" })}>
          模拟 USPS 扫件
        </button>
      </div>
    </>
  );
}
function due(s, t) {
  return (
    (t.deadline < s.now
      ? "已到期"
      : t.deadline - s.now < s.settings.dueHours * 3600
        ? "临期"
        : "截止") +
    " " +
    stamp(t.deadline)
  );
}
function logistics(p, s) {
  return p.scan
    ? p.shipped
      ? "已揽收"
      : "漏确认"
    : p.shipped
      ? s.now - p.shipped >= s.settings.scanHours * 3600
        ? "超时未扫"
        : "待揽收"
      : "—";
}
function Orders() {
  const { s, act, select, context } = useApp();
  const [q, type] = useState(""),
    [filter, setFilter] = useState("待打印"),
    [group, setGroup] = useState("全部"),
    [skip, omit] = useState<string[]>([]);
  const list = s.packages
    .filter(
      (p) =>
        (!q ||
          [p.id, p.order, p.tracking, p.shop].some((x) => x.includes(q))) &&
        (q || filter === "全部" || p.state === filter),
    )
    .sort((a, b) => lines(a).localeCompare(lines(b)));
  const shown = list.filter((p) => group === "全部" || lines(p) === group),
    picked = shown.filter((p) => !skip.includes(p.id));
  const current = s.packages.find((p) => p.id === context);
  const change = (x) => {
    setFilter(x);
    setGroup("全部");
    omit([]);
    type("");
  };
  async function batch(op, items, reason = "") {
    if (
      !confirm(
        (op === "ship" ? "确认已实际交接 " : "登记打印并生成 PDF ") +
          items.length +
          " 个包裹？",
      )
    )
      return;
    const r = await act(op, { items: items.map(version), reason });
    if (op === "print") {
      const a = document.createElement("a");
      a.href = "/api/pdf/" + r.key;
      a.download = "labels-" + r.key + ".pdf";
      a.click();
    }
    omit([]);
  }
  async function review(p) {
    const mapping = {};
    if (p.issue.startsWith("未映射")) {
      const sku = prompt(
        "输入仓库 SKU：" + s.stock.map((x) => x.sku).join(", "),
      );
      if (!sku) return;
      mapping[p.issue.slice(4)] = sku;
    }
    if (confirm("已处理 " + p.issue + "，确认纳入待打印？"))
      await act("review", { items: [version(p)], mapping });
  }
  return (
    <>
      <div className="bar title">
        <h2>发货批次</h2>
        {s.morning && (
          <a href="/api/morning" target="_blank">
            早批快照 · 仅预览
          </a>
        )}
        <span className="push" />
        <button onClick={() => act("sync")}>
          <RefreshCw />
          增量同步
        </button>
      </div>
      <div className="bar">
        {["待打印", "已打印", "已出仓", "需核对", "已取消", "全部"].map((x) => (
          <button
            key={x}
            className={filter === x ? "primary" : ""}
            onClick={() => change(x)}
          >
            {x}
          </button>
        ))}
      </div>
      <div className="card">
        <div className="bar">
          <input
            placeholder="订单 / 运单 / 店铺"
            value={q}
            onChange={(e) => {
              type(e.target.value);
              setGroup("全部");
            }}
          />
          <select value={group} onChange={(e) => setGroup(e.target.value)}>
            {["全部", ...new Set<string>(list.map(lines))].map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          <span className="push" />
          {picked.length > 0 && picked.every((p) => p.state === "待打印") && (
            <button className="primary" onClick={() => batch("print", picked)}>
              <Printer />
              打印 {picked.length} 张
            </button>
          )}
          {picked.length > 0 && picked.every((p) => p.state === "已打印") && (
            <button className="primary" onClick={() => batch("ship", picked)}>
              确认出仓 {picked.length}
            </button>
          )}
        </div>
        {current && (
          <div className="note">
            {current.id} · {current.order} · {current.tracking} ·{" "}
            {current.state} {current.issue}
            <br />
            交接 {stamp(current.shipped)} · USPS {stamp(current.scan)}{" "}
            {logistics(current, s)}{" "}
            <button
              onClick={() => {
                change(current.state);
                type(current.id);
              }}
            >
              定位
            </button>
          </div>
        )}
        <p>
          勾除例外包裹 · 顺序与 PDF 一致 · 已选 {picked.length} / {shown.length}
        </p>
        <Table heads="选|店铺 / 订单|仓库 SKU × 件数|状态|USPS|操作">
          {shown.map((p) => (
            <tr
              key={p.id}
              onClick={() => select(p.id)}
              className={p.id === context ? "selected" : ""}
            >
              <td>
                <input
                  type="checkbox"
                  checked={!skip.includes(p.id)}
                  onChange={(e) =>
                    omit(
                      e.target.checked
                        ? skip.filter((x) => x !== p.id)
                        : [...skip, p.id],
                    )
                  }
                />
              </td>
              <td>
                {p.shop}
                <small>{p.order}</small>
              </td>
              <td>
                {lines(p)}
                <small>{p.id}</small>
              </td>
              <td>
                <Chip v={p.state} />
                <small>{p.issue}</small>
              </td>
              <td>{logistics(p, s)}</td>
              <td>
                {p.state === "需核对" ? (
                  <button onClick={() => review(p)}>复核</button>
                ) : p.state === "已打印" ? (
                  <button
                    onClick={() => {
                      const r = prompt("补打原因");
                      if (r) batch("print", [p], r);
                    }}
                  >
                    补打
                  </button>
                ) : (
                  <button>查看</button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      </div>
    </>
  );
}

function Inventory() {
  const { s, act } = useApp();
  const [mode, choose] = useState("盘点"),
    [preview, set] = useState<Row[]>([]);
  const [ref, number] = useState(""),
    [reason, why] = useState("");
  function stage(rows) {
    set(
      rows.map((r) => {
        const x = s.stock.find((x) => x.sku === r.sku);
        return { ...r, version: x?.version, before: x?.good ?? 0 };
      }),
    );
  }
  return (
    <>
      <div className="bar title">
        <h2>共享库存</h2>
        <span className="push" />
        <a href="/api/export">
          <FileDown />
          导出 Excel
        </a>
      </div>
      <div className="card">
        <Table heads="SKU / 商品|合格|预占|可售|质检|翻新|报废|近7日日均 / 可售天数|预警线">
          {s.stock.map((x) => (
            <tr key={x.sku}>
              <td>
                {x.sku}
                <small>{x.name}</small>
              </td>
              <td>{x.good}</td>
              <td>{x.held}</td>
              <td>
                <Chip v={x.free + (x.free <= x.low ? " 低库存" : "")} />
              </td>
              <td>{x.inspect}</td>
              <td>{x.repair}</td>
              <td>{x.scrap}</td>
              <td>
                {x.avg === null
                  ? "历史不足"
                  : x.sales
                    ? x.avg + " / " + x.days + "天"
                    : "暂无销量"}
              </td>
              <td>
                <button
                  onClick={() => {
                    const n = prompt("设置库存预警线", x.low);
                    if (n) act("low", { sku: x.sku, low: Number(n) });
                  }}
                >
                  {x.low}
                </button>
              </td>
            </tr>
          ))}
        </Table>
      </div>
      <div className="card">
        <h3>入仓与月度盘点</h3>
        <div className="bar">
          {["盘点", "补货", "期初"].map((x) => (
            <button
              key={x}
              className={mode === x ? "primary" : ""}
              onClick={() => {
                choose(x);
                set([]);
              }}
            >
              {x}
            </button>
          ))}
        </div>
        <p>
          Excel 表头依次为
          sku、name、qty。盘点填合格实存，包含预占，排除待质检和待翻新。
        </p>
        <div className="bar">
          <input
            type="file"
            accept=".xlsx"
            onChange={async (e) =>
              stage(await api("sheet", form(e.target.files[0])))
            }
          />
          {mode === "盘点" && (
            <button
              onClick={() =>
                stage(
                  s.stock.map((x) => ({
                    sku: x.sku,
                    name: x.name,
                    qty: x.good,
                  })),
                )
              }
            >
              手动盘点
            </button>
          )}
        </div>
        {preview.length > 0 && (
          <>
            <Table heads="SKU|账面|录入数量|变动">
              {preview.map((r, i) => (
                <tr key={i}>
                  <td>{r.sku}</td>
                  <td>{r.before}</td>
                  <td>
                    <input
                      type="number"
                      min="0"
                      value={r.qty}
                      onChange={(e) =>
                        set(
                          preview.map((p, j) =>
                            i === j ? { ...p, qty: Number(e.target.value) } : p,
                          ),
                        )
                      }
                    />
                  </td>
                  <td>{mode === "盘点" ? r.qty - r.before : r.qty}</td>
                </tr>
              ))}
            </Table>
            <div className="bar">
              <input
                placeholder="唯一单据号"
                value={ref}
                onChange={(e) => number(e.target.value)}
              />
              <input
                placeholder="调整原因"
                value={reason}
                onChange={(e) => why(e.target.value)}
              />
              <button
                className="primary"
                onClick={async () => {
                  if (confirm("核对数量后确认" + mode + "？")) {
                    await act("sheet", { ref, reason, mode, rows: preview });
                    set([]);
                  }
                }}
              >
                确认{mode}
              </button>
            </div>
          </>
        )}
      </div>
    </>
  );
}
function Returns() {
  const { s, act, select, context, notify } = useApp();
  const [code, type] = useState(""),
    [found, result] = useState<any>(),
    [scan, setScan] = useState<any>(),
    [file, attach] = useState<File>();
  const current = s.tickets.find((t) => t.id === context);
  async function search(q) {
    type(q);
    result(await api("find?q=" + encodeURIComponent(q)));
  }
  async function read(f) {
    attach(f);
    result(null);
    type("");
    setScan(null);
    const data = await api("scan", form(f));
    setScan(data);
    if (data.tracking) await search(data.tracking);
    else notify("请对照照片手动输入完整退货单号");
  }
  return (
    <>
      <h2>退货核验</h2>
      <div className="card">
        <div className="bar">
          <label className="file">
            <Camera />
            拍摄面单
            <input
              type="file"
              accept="image/*"
              capture="environment"
              onChange={(e) => read(e.target.files[0])}
            />
          </label>
          <input
            value={code}
            size={27}
            placeholder="退货 Tracking Number"
            onChange={(e) => {
              type(e.target.value);
              result(null);
            }}
          />
          <button className="primary" onClick={() => search(code)}>
            <Search />
            跨店查询
          </button>
        </div>
        <p>
          示例运单{" "}
          <button
            onClick={() => {
              attach(undefined);
              setScan(null);
              search("9300000000000000000001");
            }}
          >
            9300000000000000000001
          </button>
        </p>
        {file && (
          <>
            <Preview file={file} scan={scan} />
            {scan?.source === "OCR" && (
              <p>OCR 识别的候选运单号 {scan.tracking}，请对照面单核实后再收货。</p>
            )}
            <Vision
              file={file}
              kind="面单"
              onRead={(x) => {
                type(x);
                result(null);
              }}
            />
          </>
        )}
        {found && (
          <div className="note">
            <div className="bar">
              {found.verified && <CheckCircle2 />}
              <b>{found.verified ? "已匹配退件" : "待人工核验"}</b>
              {scan?.tracking && <span className="chip good">{scan.source === "OCR" ? "RapidOCR · 印刷数字" : "ZXing · 条形码"}</span>}
              <small>{found.source} {found.missing && "未同步：" + found.missing}</small>
            </div>
            {found.returns.map((r) => (
              <div className="match" key={r.id}>
                <div><small>店铺 / 退件</small>{r.shop} · {r.id}</div>
                <div><small>原订单</small>{r.original_order}</div>
                <div><small>包裹</small>{r.parcel}</div>
                <div><small>仓库 SKU</small>{r.sku} × {r.qty}</div>
                <button onClick={() => navigator.clipboard.writeText(r.original_order)}>复制原单号</button>
              </div>
            ))}
            {found.verified ? (
              <button
                onClick={async () => {
                  const t = found.returns[0];
                  if (!s.tickets.some((x) => x.id === t.id)) {
                    if (!confirm("核验完整单号并确认收到 " + t.qty + " 件？"))
                      return;
                    await act("receive", { tracking: t.tracking });
                  }
                  select(t.id);
                }}
              >
                核验并打开退件
              </button>
            ) : (
              <p>无法唯一关联，请人工核验或重拍。</p>
            )}
          </div>
        )}
      </div>
      <div className="bar">
        {s.tickets.map((t) => (
          <button
            key={t.id}
            className={context === t.id ? "primary" : ""}
            onClick={() => select(t.id)}
          >
            {t.id} · {t.state} · {t.appeal}
          </button>
        ))}
      </div>
      {current && (
        <Ticket
          key={current.id + ":" + current.version}
          t={current}
          initial={found?.returns[0]?.id === current.id ? file : null}
        />
      )}
    </>
  );
}
function Preview({ file, scan }) {
  const [url, set] = useState("");
  useEffect(() => {
    const u = URL.createObjectURL(file);
    set(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);
  return (
    <div className="preview">
      <img src={url} />
      {scan?.codes.map(({ box: [[a, b], [x, y]] }, i) => (
        <i
          key={i}
          style={{
            left: (100 * a) / scan.size[0] + "%",
            top: (100 * b) / scan.size[1] + "%",
            width: (100 * (x - a)) / scan.size[0] + "%",
            height: (100 * (y - b)) / scan.size[1] + "%",
          }}
        />
      ))}
    </div>
  );
}
function Vision({ file, kind, onRead }) {
  const { s } = useApp();
  const [crop, set] = useState([0, 0, 100, 100]);
  if (!s.gemini) return null;
  async function send() {
    const im = await createImageBitmap(file),
      c = document.createElement("canvas");
    const [x, y, w, h] = crop;
    c.width = (im.width * Math.min(w, 100 - x)) / 100;
    c.height = (im.height * Math.min(h, 100 - y)) / 100;
    c.getContext("2d").drawImage(
      im,
      (-im.width * x) / 100,
      (-im.height * y) / 100,
    );
    if (!c.width || !c.height) throw Error("裁剪区域不能为空");
    const dialog = document.createElement("dialog");
    c.style.maxWidth = "70vw";
    c.style.maxHeight = "60vh";
    const yes = document.createElement("button"),
      no = document.createElement("button");
    yes.textContent = "确认无个人信息，发送至 Gemini";
    no.textContent = "取消";
    dialog.append(c, document.createElement("br"), no, yes);
    document.body.append(dialog);
    dialog.showModal();
    const approved = await new Promise<boolean>((resolve) => {
      dialog.onclose = () => resolve(dialog.returnValue === "yes");
      no.onclick = () => dialog.close();
      yes.onclick = () => dialog.close("yes");
    });
    dialog.remove();
    if (!approved) return;

    const blob = await new Promise<Blob>((resolve) =>
      c.toBlob(resolve, "image/jpeg"),
    );
    const r = await api("vision", form(new File([blob], "crop.jpg"), { kind }));
    onRead(r.observation);
  }
  return (
    <div>
      <p>仅截取无个人信息的区域，填写左、上、宽、高百分比</p>
      <div className="bar">
        {crop.map((n, i) => (
          <input
            type="number"
            key={i}
            min="0"
            max="100"
            value={n}
            onChange={(e) =>
              set(crop.map((v, j) => (j === i ? +e.target.value : v)))
            }
          />
        ))}
        <button onClick={send}>识别裁剪区域</button>
      </div>
    </div>
  );
}
function Ticket({ t, initial }) {
  const { s, act, load } = useApp();
  const [draft, edit] = useState(t.draft || t.templates[t.defect] || ""),
    [file, set] = useState<File>(initial),
    [kind, choose] = useState(initial ? "面单" : "商品"),
    [analysis, note] = useState("");
  const locked = ["成功", "已提交", "处理中", "失败"].includes(t.appeal);
  return (
    <div className="card">
      <div className="bar">
        <h3>{t.id} · {t.shop} · {t.sku} × {t.qty}</h3>
        <span className="push" />
        <span className="chip">原单 {t.original_order}</span>
      </div>
      <p>
        {t.tracking} · {t.state} · {t.defect}
      </p>
      {t.pending > 0 && (
        <form
          className="bar"
          onSubmit={async (e) => {
            e.preventDefault();
            const r = Object.fromEntries(new FormData(e.currentTarget));
            if (confirm("确认质检结果并更新库存？"))
              await act("grade", {
                items: [
                  {
                    ...version(t),
                    defect: r.defect,
                    good: +r.good,
                    repair: +r.repair,
                    scrap: +r.scrap,
                  },
                ],
              });
          }}
        >
          <select name="defect">
            {s.defects.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
          {["good", "repair", "scrap"].map((k, i) => (
            <label key={k}>
              {["合格", "翻新", "报废"][i]}{" "}
              <input
                required
                type="number"
                min="0"
                name={k}
                defaultValue={i === 0 ? t.pending : 0}
              />
            </label>
          ))}
          <button>确认质检</button>
        </form>
      )}
      <h3>
        证据与申诉 · <Chip v={t.appeal} />
      </h3>
      <p>
        {[due(s, t), t.receipt, t.feedback].filter(Boolean).join(" · ")}
      </p>
      <div className="bar">
        {t.photos.map((p, i) => (
          <a key={i} href={"/api/photo/" + p.id} target="_blank">
            {p.kind} #{i + 1} {p.observation}
          </a>
        ))}
      </div>
      {!locked && (
        <>
          <div className="bar">
            <select value={kind} onChange={(e) => choose(e.target.value)}>
              <option>面单</option>
              <option>商品</option>
            </select>
            <label className="file">
              <Camera /> 上传{kind}照片
              <input
                type="file"
                accept="image/*"
                onChange={(e) => {
                  set(e.target.files[0]);
                  note("");
                }}
              />
            </label>
          </div>
          {file && (
            <>
              <Preview file={file} scan={null} />
              <Vision file={file} kind={kind} onRead={note} />
              <p>{analysis}</p>
              <button
                onClick={async () => {
                  await api(
                    "evidence",
                    form(file, {
                      ...version(t),
                      kind,
                      observation: analysis,
                      key: uuid(),
                    }),
                  );
                  await load();
                }}
              >
                保存{kind}证据
              </button>
            </>
          )}
        </>
      )}
      <div className="bar">
        {["面单", "商品"].map(k => <span key={k} className={t.photos.some(p => p.kind === k) ? "chip good" : "chip warn"}>
          {k}照片 · {t.photos.filter(p => p.kind === k).length} 张
        </span>)}
        <small>提交前核对证据与英文申诉理由</small>
      </div>
      {t.templates[t.defect] && (
        <label>
          英文申诉模板{" "}
          <select
            disabled={locked}
            value={Object.keys(t.templates).find((name) => t.templates[name] === draft) || ""}
            onChange={(e) => edit(t.templates[e.target.value])}
          >
            <option value="" disabled>自定义草稿</option>
            {Object.keys(t.templates).map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </label>
      )}
      {t.templates[t.defect] && <textarea
        aria-label="英文申诉草稿"
        value={draft}
        disabled={locked}
        onChange={(e) => edit(e.target.value)}
      />}
      {!locked && t.templates[t.defect] && (
        <div className="bar">
          <button onClick={() => act("draft", { ...version(t), draft })}>
            保存草稿
          </button>
          <button
            className="primary"
            onClick={() =>
              confirm("核对材料并提交模拟申诉？") &&
              act("submit", { ...version(t), draft })
            }
          >
            提交申诉 · 演示仓
          </button>
        </div>
      )}
      <button onClick={() => act("sync")}>更新平台进度</button>
    </div>
  );
}
function Repair() {
  const { s, act } = useApp(),
    list = s.tickets.filter((t) => t.repair);
  const [qty, set] = useState<Row>({});
  return (
    <div className="card">
      <h2>集中翻新</h2>
      <p>输入每个退件的翻新合格数和报废数，余量继续待翻新。</p>
      <Table heads="退货单|SKU|原因|待翻新|合格|报废">
        {list.map((t) => (
          <tr key={t.id}>
            <td>{t.id}</td>
            <td>{t.sku}</td>
            <td>{t.defect}</td>
            <td>{t.repair}</td>
            {["good", "scrap"].map((k) => (
              <td key={k}>
                <input
                  type="number"
                  min="0"
                  value={qty[t.id + k] || 0}
                  onChange={(e) => set({ ...qty, [t.id + k]: +e.target.value })}
                />
              </td>
            ))}
          </tr>
        ))}
      </Table>
      <button
        className="primary"
        disabled={!list.length}
        onClick={async () => {
          const items = list
            .map((t) => ({
              ...version(t),
              good: qty[t.id + "good"] || 0,
              scrap: qty[t.id + "scrap"] || 0,
            }))
            .filter((x) => x.good + x.scrap);
          if (items.length && confirm("确认本批次翻新入库及报废？")) {
            await act("repair", { items });
            set({});
          }
        }}
      >
        批量确认
      </button>
    </div>
  );
}
function Audit() {
  const { s, context, select } = useApp();
  const [q, type] = useState("");
  const task = s.tasks.find(t => t.id === context);
  const trace = s.events.filter(e => e.trace === context).reverse();
  return (
    <>
      <h2>执行记录</h2>
      <div className="card">
        <div className="bar">
          <h3>助手任务</h3>
          <span className="push" />
          <select aria-label="查看任务" value={task?.id || ""} onChange={e => select(e.target.value)}>
            <option value="">全部流水</option>
            {[...s.tasks].reverse().map(t => <option key={t.id} value={t.id}>
              {stamp(t.at)} · {t.question.slice(0, 26)}
            </option>)}
          </select>
        </div>
        {task && <>
          <p>{task.question}</p>
          <small>{task.actor} · {task.channel} · {task.id}</small>
          <div className="timeline">
            {trace.map(e => <div key={e.id} className={e.kind === "权限拒绝" ? "blocked" : ""}>
              <b>{e.kind === "任务 done" ? "执行完成" : e.kind}</b>
              <small>{e.detail.reason || (e.detail.ms != null ? e.detail.ms + " ms" : e.sku || stamp(e.at))}</small>
            </div>)}
          </div>
          <div className="note">{task.answer || "处理中…"}</div>
        </>}
      </div>
      <div className="card">
      <h3>{task ? "关联流水" : "操作流水"}</h3>
      <input
        value={q}
        onChange={(e) => type(e.target.value)}
        placeholder="任务号 / SKU / 操作人"
      />
      <Table heads="洛杉矶时间|员工|操作|对象 / SKU|明细">
        {(task ? trace : s.events)
          .filter((x) => JSON.stringify(x).includes(q))
          .map((e) => (
            <tr key={e.id}>
              <td>{stamp(e.at)}</td>
              <td>{e.actor}</td>
              <td>{e.kind}</td>
              <td>
                {e.ref} {e.sku}
                <small>{e.trace}</small>
              </td>
              <td>
                <details>
                  <summary>展开</summary>
                  <pre>{JSON.stringify(e.detail, null, 2)}</pre>
                </details>
              </td>
            </tr>
          ))}
      </Table>
    </div>
    </>
  );
}
function Settings() {
  const { s, act } = useApp();
  return (
    <form
      className="card settings"
      onSubmit={(e) => {
        e.preventDefault();
        const r = Object.fromEntries(new FormData(e.currentTarget));
        act("settings", {
          ...r,
          dueHours: +r.dueHours,
          scanHours: +r.scanHours,
        });
      }}
    >
      <h2>仓库设置</h2>
      <p>America/Los_Angeles · 09:30 · 仅工作台提醒</p>
      <label>
        未扫件提醒（小时）
        <input
          name="scanHours"
          type="number"
          min="0"
          defaultValue={s.settings.scanHours}
        />
      </label>
      <label>
        申诉临期提前量（小时）
        <input
          name="dueHours"
          type="number"
          min="0"
          defaultValue={s.settings.dueHours}
        />
      </label>
      <label>
        模拟店铺离线
        <select name="offline" defaultValue={s.settings.offline}>
          <option value="">全部在线</option>
          {s.shops.map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </label>
      <label>
        个人助手偏好
        <input name="preference" defaultValue={s.preference} maxLength={256} />
      </label>
      <button className="primary">保存设置</button>
    </form>
  );
}
createRoot(document.getElementById("root")).render(<App />);
