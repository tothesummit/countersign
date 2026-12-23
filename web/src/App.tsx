import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Depth, type EarningsCalendar, type Library, type Notice, type Order, type Position, type Quote, type Status } from "./api";
import { Approval, useDesk } from "./approval/Desk";
import Chart from "./chart/Chart";
import Options, { type Draft } from "./desks/Options";
import Portfolio from "./desks/Portfolio";
import Review from "./desks/Review";
import { askText, tell } from "./lib/Ask";
import Layouts from "./lib/Layouts";
import { SYMBOL, pct, px, qty as size } from "./lib/format";
import { breakEven, canBreakEven } from "./lib/moves";
import { orderAt, say, type Setup } from "./lib/orders";
import SymbolBox from "./lib/SymbolBox";
import { stored as saved, useStored } from "./lib/stored";
import Agents from "./panels/Agents";
import Alerts from "./panels/Alerts";
import Book from "./panels/Book";
import Earnings, { reportDay, reportSoon } from "./panels/Earnings";
import Journal from "./panels/Journal";
import Keys from "./panels/Keys";
import Messages, { useMessages } from "./panels/Messages";
import News from "./panels/News";
import Scan from "./panels/Scan";
import Watchlist, { type List } from "./panels/Watchlist";
import Ladder from "./trade/Ladder";
import Tape from "./trade/Tape";
import Ticket from "./trade/Ticket";

const TABS = ["messages", "scan", "earnings", "news", "alerts", "agents", "journal", "keys"] as const;
type Tab = (typeof TABS)[number];
const DESKS = ["Trade", "Options", "Portfolio", "Review"] as const;
type DeskName = (typeof DESKS)[number];
const KEYS: [string, string][] = [["B", "buy at the bid"], ["S", "sell at the ask"], ["F", "flatten"], ["X", "cancel all in this symbol"], ["E", "stop to break-even"]];

export default function App() {
  const [status, setStatus] = useState<Status | null>(null);
  const [statusErr, setStatusErr] = useState("");
  const [account, setAccount] = useState<string>(() => saved("cs.account", ""));
  const [symbol, setSymbol] = useState<string>(() => saved("cs.symbol", "SPY"));
  const [lists, setLists] = useState<List[] | null>(null);
  const [shown, setShown] = useState<Record<number, string[]>>({});       // what each list pane needs quotes for
  const [pane, setPane] = useState(0);
  const [view, setView] = useStored<DeskName>("cs.desk", "Trade");
  const [charts, setCharts] = useStored<1 | 2 | 4 | 6>("cs.charts", 1);
  const [hot, setHot] = useStored("cs.hotkeys", false);
  const [lib, setLib] = useState<Library | null>(null);
  const [draft, setDraft] = useState<Draft>({ symbol: "", legs: [], qty: "1" });
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const [depth, setDepth] = useState<Depth | null>(null);
  const [positions, setPositions] = useState<Position[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [tab, setTab] = useState<Tab>(() => saved("cs.tab", "messages"));
  const [centerTab, setCenterTab] = useState<"ladder" | "ticket" | "tape">(() => saved("cs.center", "ladder"));
  const [notices, setNotices] = useState<(Notice & { id: number })[]>([]);
  const [version, setVersion] = useState(0);
  const [cal, setCal] = useState<EarningsCalendar | null>(null);
  const [calErr, setCalErr] = useState("");
  const [setup, setSetup] = useState<Setup>(() => ({ account: "", qty: "10", tif: "day", stop: "", target: "", ext: false, ...saved<Partial<Setup>>("cs.setup", {}) }));
  const [streamLive, setStreamLive] = useState(false);

  // ---------------------------------------------------------- status and book
  const refreshStatus = useCallback(() => api.status().then((s) => { setStatus(s); setStatusErr(""); }).catch((e) => setStatusErr(e.message)), []);
  const refreshBook = useCallback(() => {
    api.positions().then(setPositions).catch(() => undefined);
    api.orders().then(setOrders).catch(() => undefined);
  }, []);
  const refreshAll = useCallback(() => { refreshStatus(); refreshBook(); setVersion((v) => v + 1); }, [refreshStatus, refreshBook]);
  useEffect(() => { refreshStatus(); const t = setInterval(refreshStatus, 10_000); return () => clearInterval(t); }, [refreshStatus]);
  useEffect(() => { refreshBook(); const t = setInterval(refreshBook, status?.demo ? 1500 : 3000); return () => clearInterval(t); }, [refreshBook, status?.demo]);

  const accounts = status?.accounts ?? [];
  const acct = accounts.find((a) => a.id === account) ?? accounts[0];
  useEffect(() => { if (acct && acct.id !== account) setAccount(acct.id); }, [acct, account]);
  useEffect(() => { localStorage.setItem("cs.account", JSON.stringify(account)); setSetup((s) => ({ ...s, account })); }, [account]);
  useEffect(() => { localStorage.setItem("cs.symbol", JSON.stringify(symbol)); }, [symbol]);
  useEffect(() => { localStorage.setItem("cs.tab", JSON.stringify(tab)); }, [tab]);
  useEffect(() => { localStorage.setItem("cs.center", JSON.stringify(centerTab)); }, [centerTab]);
  useEffect(() => { const { account: _a, ...rest } = setup; localStorage.setItem("cs.setup", JSON.stringify(rest)); }, [setup]);

  // ---------------------------------------------------------- lists and the user's own formulas
  const loadLib = useCallback(() => { api.library().then(setLib).catch(() => undefined); }, []);
  useEffect(() => { loadLib(); api.watchlists().then((d) => setLists(d.lists)).catch(() => setLists([{ name: "Main", symbols: ["SPY"] }])); }, [loadLib]);
  const saveLists = (next: List[]) => { setLists(next); api.saveWatchlists(next).catch(() => undefined); };
  const show = useCallback((slot: number, syms: string[]) => setShown((o) => ({ ...o, [slot]: syms })), []);
  const held = useMemo(() => [...new Set(positions.filter((p) => p.account === acct?.id).map((p) => p.underlying ?? p.symbol))].sort(), [positions, acct?.id]);

  // ---------------------------------------------------------- earnings dates: one download a day, shared by the tab and the quote bar
  const calKey = status?.keys["data.alphavantage"];
  useEffect(() => {
    if (calKey === undefined) return;
    const load = () => api.earnings().then((c) => { setCal(c); setCalErr(""); }).catch((e) => setCalErr(e.message));
    load();
    const t = setInterval(load, 3_600_000);
    return () => clearInterval(t);
  }, [calKey]);
  const mine = useMemo(() => [...new Set([...held, ...(lists ?? []).flatMap((l) => l.symbols)])].filter((s) => SYMBOL.test(s)).sort(), [held, lists]);
  const report = cal?.rows.find((r) => r.symbol === symbol);

  // ---------------------------------------------------------- quotes: the stream, with polling as the fallback
  const watched = useMemo(() => [...new Set([symbol, ...Object.values(shown).flat(), ...positions.map((p) => p.underlying ?? p.symbol)])].filter(Boolean).sort().slice(0, 200), [symbol, shown, positions]);
  const key = watched.join(",");
  useEffect(() => {
    if (!key || !status?.auth.ok) return;
    let poll: ReturnType<typeof setInterval> | null = null;
    setDepth(null);
    const es = new EventSource(`/api/stream?symbols=${encodeURIComponent(key)}&depth=${encodeURIComponent(symbol)}`);
    es.onmessage = (m) => {
      const d = JSON.parse(m.data);
      setStreamLive(true);
      if (d.q) setQuotes((old) => {
        const next = { ...old };
        for (const [s, f] of Object.entries(d.q)) next[s] = { ...(old[s] ?? { symbol: s }), ...(f as Quote) };
        return next;
      });
      if (d.book && d.book.symbol === symbol) setDepth(d.book);
    };
    es.onerror = () => {
      setStreamLive(false);
      if (!poll) poll = setInterval(() => api.quotes(watched).then((q) => setQuotes((o) => ({ ...o, ...q }))).catch(() => undefined), 2000);
    };
    return () => { es.close(); if (poll) clearInterval(poll); };
  }, [key, symbol, status?.auth.ok]); // eslint-disable-line

  // ---------------------------------------------------------- notices
  useEffect(() => {
    const es = new EventSource("/api/events");
    let n = 0;
    es.onmessage = (m) => {
      const d = JSON.parse(m.data) as Notice;
      if (d.kind === "hello") return;
      const id = ++n + Date.now();
      setNotices((xs) => [...xs.slice(-4), { ...d, id }]);
      setTimeout(() => setNotices((xs) => xs.filter((x) => x.id !== id)), 9000);
      if (d.kind === "fill" || d.kind === "reject" || d.kind === "halt") refreshAll();
      if (d.kind === "agent" || d.kind === "alert") setVersion((v) => v + 1);
    };
    return () => es.close();
  }, [refreshAll]);

  const desk = useDesk(refreshAll);
  const board = useMessages(version);
  const q = quotes[symbol];
  const position = positions.find((p) => p.symbol === symbol && p.account === acct?.id && p.asset === "stock");
  const symOrders = orders.filter((o) => o.symbol === symbol && o.account === acct?.id && !o.legs.length && (o.status === "working" || o.status === "pending"));

  // Keys stage a ticket. Only the Send button sends one.
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.altKey && /^Digit[1-4]$/.test(e.code)) { e.preventDefault(); setView(DESKS[+e.code.slice(5) - 1]); return; }
      if (/INPUT|TEXTAREA|SELECT/.test((e.target as HTMLElement).tagName) || e.metaKey || e.ctrlKey || e.altKey) return;
      if (!hot || view !== "Trade" || !acct) return;
      const side = { b: "buy", s: "sell" }[e.key.toLowerCase()] as "buy" | "sell" | undefined;
      if (side) {
        const at = side === "buy" ? q?.bid : q?.ask, t = at ? orderAt(side, at, symbol, q, position?.qty ?? 0, setup) : null;
        if (t?.qty) desk.propose(() => api.preview({ ...t, text: `key ${e.key.toUpperCase()}: ${say(t)}` })); else desk.tell(at ? "Set a share count on the ladder first." : `No quote for ${symbol}.`);
      } else if (e.key === "f" && position) desk.propose(() => api.flatten(acct.id, symbol));
      else if (e.key === "x" && symOrders.length) desk.ask(`Cancel every resting ${symbol} order (${symOrders.length})`, "Cancel all", async () => `Cancelled ${(await api.cancelAll(acct.id, symbol)).cancelled}.`);
      else if (e.key === "e") { const stop = canBreakEven(position, q?.last, orders); if (stop) breakEven(desk, position!, stop); else desk.tell("No stop to move: you need a profit and a stop that still risks a loss."); }
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [hot, view, acct, q, symbol, position, symOrders, orders, setup, desk, setView]);

  const halt = async () => {
    if (status?.halt) {
      const typed = await askText("Type RESUME to clear the halt and allow sends and agents again");
      if (typed == null) return;
      try { await api.halt(false, typed); } catch (e) { tell((e as Error).message); }
    } else {
      await api.halt(true);
      desk.clear();
    }
    refreshAll();
  };
  const toggleExecution = async () => {
    if (!acct) return;
    try {
      if (acct.execution) await api.execution(acct.id, false);
      else {
        const typed = await askText(`Execution lets approved orders route to ${status?.broker.name}. Type the account name to turn it on:\n${acct.label}`);
        if (typed == null) return;
        await api.execution(acct.id, true, typed);
      }
    } catch (e) { tell((e as Error).message); }
    refreshAll();
  };

  if (!status) {
    return <div className="boot">{statusErr ? <><b>Countersign isn't answering.</b><p>{statusErr}</p></> : "Starting…"}</div>;
  }
  const auth = status.auth;
  const hoursLeft = auth.expires_at ? (auth.expires_at - Date.now() / 1000) / 3600 : null;

  return (
    <div className="app">
      <header className="top">
        <div className="brand"><svg width="18" height="18" viewBox="0 0 32 32" aria-hidden="true"><path d="M7 17l6 6 12-14" stroke="currentColor" strokeWidth="3.4" fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>Countersign</div>
        <span className={`tag ${status.demo ? "demo" : ""}`}>{status.demo ? "DEMO · simulated" : status.broker.name}</span>
        <nav className="desks" aria-label="Workspaces">{DESKS.map((d, i) => <button key={d} type="button" title={`Alt+${i + 1}`} aria-current={view === d} className={view === d ? "on" : ""} onClick={() => setView(d)}>{d}</button>)}</nav>
        <select className="acct" aria-label="Account" value={acct?.id ?? ""} onChange={(e) => setAccount(e.target.value)}>
          {accounts.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
        </select>
        {acct ? <button type="button" className={`switch ${acct.execution ? "on" : ""}`} onClick={toggleExecution} title="Per-account execution switch">
          <span className="dot" />Execution {acct.execution ? "ON" : "off"}
        </button> : null}
        <span className="grow" />
        <Layouts />
        {hoursLeft != null ? <span className={`tag ${auth.warn || hoursLeft < 24 ? "warnbg" : "muted"}`}>Schwab login {hoursLeft > 48 ? `${Math.floor(hoursLeft / 24)}d` : `${Math.max(0, Math.floor(hoursLeft))}h`} left</span> : null}
        <span className={`tag ${streamLive ? "live" : "muted"}`}>{streamLive ? "● live" : "○ polling"}</span>
        <button type="button" className={`halt ${status.halt ? "on" : ""}`} onClick={halt}>{status.halt ? "HALTED · clear" : "Halt"}</button>
      </header>
      {!auth.ok ? <div className="banner bad">{status.broker.name}: {auth.detail}. Nothing below is live. <button type="button" className="link" onClick={() => setTab("keys")}>Open Keys</button></div> : null}
      {status.halt ? <div className="banner bad">Halted{status.halt_reason ? `: ${status.halt_reason}` : ""}. No order sends and no agent evaluates until you clear it by hand.</div> : null}

      <main className={`panes ${view === "Trade" ? "" : "wide"}`}>
        {view === "Trade" && lists ? (
          <aside className="left">
            {[0, 1].map((i) => <Watchlist key={i} slot={i} lists={lists} onLists={saveLists} held={held} quotes={quotes} symbol={symbol} onPick={setSymbol} onShow={show} active={pane === i} onActive={() => setPane(i)} lib={lib} onLib={loadLib} />)}
          </aside>
        ) : null}

        <section className="center">
          <div className="quote-bar">
            <SymbolBox symbol={symbol} onPick={setSymbol} />
            <span className="big">{px(q?.last)}</span>
            <span className={(q?.change_pct ?? 0) < 0 ? "neg" : "pos"}>{pct(q?.change_pct)}</span>
            <span className="muted small">bid {px(q?.bid)} × {q?.bid_size ? size(q.bid_size) : "—"} · ask {px(q?.ask)} × {q?.ask_size ? size(q.ask_size) : "—"}</span>
            <span className="muted small hide-narrow">H {px(q?.high)} · L {px(q?.low)} · Vol {q?.volume ? size(q.volume) : "—"}</span>
            {report ? <span className={`report small ${reportSoon(report) ? "warn" : "muted"}`} title={`${report.name}: ${reportDay(report.date)}, ${report.when || "a projected date that can be more than a week off"}`}>Earnings {report.when ? "" : "~"}{reportDay(report.date).slice(5)}</span> : null}
            <span className="grow" />
            {view === "Trade" ? <>
              <div className="seg tiny" role="group" aria-label="Charts shown">{([1, 2, 4, 6] as const).map((n) => <button key={n} type="button" className={charts === n ? "on" : ""} onClick={() => setCharts(n)}>{n}{n === 1 ? " chart" : ""}</button>)}</div>
              <button type="button" className={`chip ${hot ? "on" : ""}`} title={`Keys stage a ticket; only Send sends it.\n${KEYS.map(([k, v]) => `${k}: ${v}`).join("\n")}`} onClick={() => setHot(!hot)}>Keys {hot ? "on" : "off"}</button>
            </> : null}
          </div>
          {view === "Trade" ? (
            <>
              <div className="center-split">
                <div className={`charts n${charts}`}>
                  {Array.from({ length: charts }, (_, i) => <Chart key={i} slot={i} small={charts >= 4} page={symbol} quotes={quotes} orders={symOrders} position={position} desk={desk} lib={lib} onLib={loadLib} onAlert={() => { setVersion((v) => v + 1); setTab("alerts"); }} />)}
                </div>
                <div className="trade-col">
                  <div className="seg wide">
                    {(["ladder", "ticket", "tape"] as const).map((t) => <button key={t} type="button" className={centerTab === t ? "on" : ""} onClick={() => setCenterTab(t)}>{t[0].toUpperCase() + t.slice(1)}</button>)}
                  </div>
                  {centerTab === "ladder" ? <Ladder symbol={symbol} quote={q} depth={depth} account={acct} positions={positions} orders={orders} setup={setup} onSetup={(s) => setSetup((o) => ({ ...o, ...s }))} desk={desk} />
                    : centerTab === "ticket" ? <Ticket symbol={symbol} quote={q} account={acct} positions={positions} desk={desk} onSymbol={setSymbol} onAccount={setAccount} /> : <Tape symbol={symbol} quote={q} />}
                </div>
              </div>
              <Book account={acct} positions={positions} orders={orders} quotes={quotes} onPick={setSymbol} desk={desk} />
            </>
          ) : (
            <div className="desk">
              {view === "Options" ? <Options symbol={symbol} account={acct} positions={positions} desk={desk} supported={status.capabilities.options} draft={draft} onDraft={setDraft} /> : null}
              {view === "Portfolio" ? <Portfolio account={acct} desk={desk} version={version} onPick={setSymbol} onDraft={(d) => { setDraft(d); setSymbol(d.symbol); setView("Options"); }} /> : null}
              {view === "Review" ? <Review account={acct} version={version} onPick={setSymbol} /> : null}
            </div>
          )}
        </section>

        <aside className="right">
          <nav className="tabs">
            {TABS.map((t) => <button key={t} type="button" className={tab === t ? "on" : ""} onClick={() => setTab(t)}>{t[0].toUpperCase() + t.slice(1)}{t === "messages" && board.unread ? <i className="unread-dot">{board.unread}</i> : null}</button>)}
          </nav>
          <div className="tab-body">
            {tab === "messages" ? <Messages board={board} onPick={setSymbol} /> : null}
            {tab === "scan" ? <Scan symbol={symbol} onPick={setSymbol} onSave={(symbols) => saveLists([...(lists ?? []).filter((l) => l.name !== "Scan results"), { name: "Scan results", symbols }])} /> : null}
            {tab === "earnings" ? <Earnings cal={cal} err={calErr} mine={mine} symbol={symbol} onPick={setSymbol} onKeys={() => setTab("keys")} /> : null}
            {tab === "news" ? <News symbol={symbol} supported={status.capabilities.news} broker={status.broker.name} /> : null}
            {tab === "agents" ? <Agents accounts={accounts} model={status.model} version={version} /> : null}
            {tab === "alerts" ? <Alerts symbol={symbol} quote={q} version={version} lib={lib} /> : null}
            {tab === "journal" ? <Journal version={version} /> : null}
            {tab === "keys" ? <Keys status={status} onDone={refreshStatus} /> : null}
          </div>
          <Approval desk={desk} accounts={accounts} halted={status.halt} onChanged={refreshAll} />
        </aside>
      </main>

      <div className="toasts" aria-live="polite">
        {notices.map((n) => (
          <div key={n.id} className={`toast ${n.kind}`}><b>{n.title ?? n.kind}</b><span>{n.text}</span></div>
        ))}
      </div>
    </div>
  );
}
