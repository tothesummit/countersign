import { useEffect, useMemo, useState } from "react";
import { api, type Account, type Analysis, type Chain, type Leg, type OptionQuote, type Position } from "../api";
import type { Desk } from "../approval/Desk";
import { num, px, qty as size, tone, usd } from "../lib/format";
import { PRESETS, actionFor, day, daysTo, market, nameOf, parse, preset, sign } from "../lib/options";
import Payoff from "./Payoff";

export interface Draft { symbol: string; legs: Leg[]; qty: string }
const VIEWS = { Basics: ["volume", "open_interest", "iv", "delta"], Greeks: ["delta", "gamma", "theta", "vega"] } as const;
type Col = (typeof VIEWS)[keyof typeof VIEWS][number];
const HEAD: Record<Col, string> = { volume: "Vol", open_interest: "Open int", iv: "IV", delta: "Delta", gamma: "Gamma", theta: "Theta", vega: "Vega" };
const show = (q: OptionQuote | null, c: Col) => { const v = q?.[c]; return v == null ? "" : c === "iv" ? `${(v * 100).toFixed(1)}%` : c === "volume" || c === "open_interest" ? size(v) : v.toFixed(c === "gamma" ? 3 : 2); };

/** The chain, a spread builder, and what the order would make or lose. */
export default function Options({ symbol, account, positions, desk, supported, draft, onDraft }: {
  symbol: string; account?: Account; positions: Position[]; desk: Desk; supported: boolean; draft: Draft; onDraft: (d: Draft) => void;
}) {
  const [expiries, setExpiries] = useState<string[]>([]);
  const [expiry, setExpiry] = useState("");
  const [chain, setChain] = useState<Chain | null>(null);
  const [span, setSpan] = useState(10);
  const [view, setView] = useState<keyof typeof VIEWS>("Basics");
  const [err, setErr] = useState("");
  const held = useMemo(() => positions.filter((p) => p.account === account?.id && p.asset === "option" && p.underlying === symbol), [positions, account?.id, symbol]);
  const legs = draft.symbol === symbol ? draft.legs : [];
  const setLegs = (next: Leg[]) => onDraft({ symbol, legs: next, qty: draft.symbol === symbol ? draft.qty : "1" });

  useEffect(() => {
    if (!supported) return;
    let live = true;
    setExpiries([]); setExpiry(""); setChain(null); setErr("");
    api.expirations(symbol).then((e) => {
      if (!live) return;
      setExpiries(e);
      setExpiry(e.find((x) => daysTo(x) >= 25) ?? e[e.length - 1] ?? "");
      if (!e.length) setErr(`No options listed on ${symbol}.`);
    }).catch((e) => live && setErr(e.message));
    return () => { live = false; };
  }, [symbol, supported]);
  useEffect(() => {
    if (!expiry) return;
    let live = true;
    const load = () => api.chain(symbol, expiry).then((c) => { if (live) { setChain(c); setErr(""); } }).catch((e) => live && setErr(e.message));
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 5000);
    return () => { live = false; clearInterval(t); };
  }, [symbol, expiry]);

  if (!supported) return <div className="desk-empty">This broker's adapter doesn't do options yet.</div>;
  const spot = chain?.spot ?? null, all = chain && chain.expiry === expiry ? chain.rows : [];
  const below = spot ? all.filter((r) => r[0] < spot).length : Math.floor(all.length / 2);
  const rows = span ? all.slice(Math.max(0, below - span), below + span) : all;
  const cols = VIEWS[view];

  const click = (q: OptionQuote | null, buy: boolean) => {
    if (!q) return;
    const have = legs.find((l) => l.symbol === q.symbol);
    if (have && (sign(have) > 0) === buy) { setLegs(legs.filter((l) => l !== have)); return; }
    if (!have && legs.length === 4) { desk.tell("An order holds four legs at most."); return; }
    setLegs([...legs.filter((l) => l !== have), { symbol: q.symbol, action: actionFor(q.symbol, buy, held), ratio: 1 }]);
  };
  const price = (q: OptionQuote | null, buy: boolean) => {
    const leg = q && legs.find((l) => l.symbol === q.symbol && sign(l) > 0 === buy);
    return <td className={`num quote ${leg ? (buy ? "bought" : "sold") : ""}`}><button type="button" disabled={!q} title={buy ? "Buy at the ask" : "Sell at the bid"} onClick={() => click(q, buy)}>{q ? px(buy ? q.ask : q.bid) : ""}</button></td>;
  };
  const start = async (name: string) => {
    if (!chain) return;
    try { setLegs(await preset(name as (typeof PRESETS)[number], chain, expiries, held)); setErr(""); } catch (e) { setErr((e as Error).message); }
  };

  return (
    <div className="options">
      <section className="chain">
        <div className="desk-bar">
          <select aria-label="Expiry" value={expiry} onChange={(e) => setExpiry(e.target.value)}>{expiries.map((e) => <option key={e} value={e}>{day(e)} · {daysTo(e)} days</option>)}</select>
          <label>Strikes<select value={span} onChange={(e) => setSpan(+e.target.value)}>{[6, 10, 20, 0].map((n) => <option key={n} value={n}>{n ? n * 2 : "all"}</option>)}</select></label>
          <div className="seg">{Object.keys(VIEWS).map((v) => <button key={v} type="button" className={view === v ? "on" : ""} onClick={() => setView(v as keyof typeof VIEWS)}>{v}</button>)}</div>
          <span className="grow" />
          <select aria-label="Start from a common shape" value="" onChange={(e) => start(e.target.value)}><option value="">Start from…</option>{PRESETS.map((p) => <option key={p}>{p}</option>)}</select>
        </div>
        {err ? <div className="bad pad">{err}</div> : null}
        <div className="chain-body">
          <table className="wl chain-table">
            <thead>
              <tr><th colSpan={cols.length + 2}>Calls</th><th>{symbol} {px(spot)}</th><th colSpan={cols.length + 2}>Puts</th></tr>
              <tr>{cols.map((c) => <th key={c}>{HEAD[c]}</th>)}<th>Bid</th><th>Ask</th><th>Strike</th><th>Bid</th><th>Ask</th>{cols.map((c) => <th key={c}>{HEAD[c]}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map(([k, c, p]) => {
                const own = (q: OptionQuote | null) => held.find((h) => h.symbol === q?.symbol)?.qty;
                return (
                  <tr key={k}>
                    {cols.map((x) => <td key={x} className={`num ${spot && k < spot ? "itm" : ""}`}>{show(c, x)}</td>)}{price(c, false)}{price(c, true)}
                    <td className="strike">{own(c) ? <i className="own" title="You hold this call">{own(c)}</i> : null}{k}{own(p) ? <i className="own" title="You hold this put">{own(p)}</i> : null}</td>
                    {price(p, false)}{price(p, true)}{cols.map((x) => <td key={x} className={`num ${spot && k > spot ? "itm" : ""}`}>{show(p, x)}</td>)}
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!chain && !err ? <p className="muted pad">Loading the chain…</p> : null}
        </div>
      </section>
      <Builder key={symbol} symbol={symbol} account={account} positions={positions} desk={desk} legs={legs} onLegs={setLegs} qty={draft.qty} onQty={(qty) => onDraft({ symbol, legs, qty })} />
    </div>
  );
}

function Builder({ symbol, account, positions, desk, legs, onLegs, qty, onQty }: {
  symbol: string; account?: Account; positions: Position[]; desk: Desk; legs: Leg[]; onLegs: (l: Leg[]) => void; qty: string; onQty: (q: string) => void;
}) {
  const [typed, setTyped] = useState<string | null>(null);        // null follows the middle of the market
  const [pays, setPays] = useState<boolean | null>(null);
  const [tif, setTif] = useState<"day" | "gtc">("day");
  const [days, setDays] = useState(0);
  const [shift, setShift] = useState(0);
  const [shares, setShares] = useState(false);
  const [a, setA] = useState<(Analysis & { priced: boolean }) | null>(null);      // the first answer brings the quotes, the next one the price
  const [err, setErr] = useState("");
  const key = JSON.stringify(legs), n = Math.floor(num(qty) ?? 0);
  useEffect(() => { setTyped(null); setPays(null); setDays(0); setA(null); setErr(""); }, [key]);

  const stock = positions.find((p) => p.account === account?.id && p.symbol === symbol && p.asset === "stock");
  const m = a ? market(legs, a.quotes) : null;
  const debit = pays ?? (m ? m.mid >= 0 : legs.length ? sign(legs[0]) > 0 : true);
  const amount = typed == null ? (m ? Math.abs(m.mid) : null) : typed.trim() === "0" ? 0 : num(typed);
  const net = amount == null ? null : debit ? amount : -amount;

  useEffect(() => {
    if (!legs.length) return;
    let live = true;
    const withStock = shares && stock ? { shares: stock.qty, share_cost: stock.avg ?? 0 } : {};
    const load = () => api.analyze({ symbol, legs, qty: n || 1, price: net ?? 0, days, iv_shift: shift, ...withStock }).then((x) => { if (live) { setA({ ...x, priced: net != null }); setErr(""); } }).catch((e) => live && setErr(e.message));
    const first = setTimeout(load, 120), t = setInterval(() => { if (!document.hidden) load(); }, 3000);
    return () => { live = false; clearTimeout(first); clearInterval(t); };
  }, [symbol, key, n, net, days, shift, shares, stock?.qty]); // eslint-disable-line

  if (!legs.length) {
    return (
      <section className="builder">
        <p className="muted">Click an ask to buy that contract, or a bid to sell it. Up to four legs make one order at one price. Or start from a common shape.</p>
        <p className="muted small">Curves and greeks here use Black-Scholes with the broker's implied volatility. They are estimates.</p>
      </section>
    );
  }
  const use = (v: number) => { setTyped(Math.abs(v).toFixed(2)); setPays(v >= 0); };
  const until = a?.days ?? 0, when = days ? `in ${days} day${days === 1 ? "" : "s"}` : "today";
  const g = a?.greeks;
  return (
    <section className="builder">
      <div className="row gap"><b className="grow">{a ? a.kind[0].toUpperCase() + a.kind.slice(1) : "…"} on {symbol}</b><button type="button" className="link small" onClick={() => onLegs(legs.map((l) => ({ ...l, action: actionFor(l.symbol, sign(l) < 0, positions.filter((p) => p.account === account?.id)) })))}>flip</button><button type="button" className="link small" onClick={() => onLegs([])}>clear</button></div>
      <table className="wl legs"><tbody>
        {legs.map((l, i) => {
          const q = a?.quotes[l.symbol], c = parse(l.symbol);
          const swap = (x: Partial<Leg>) => onLegs(legs.map((y, k) => (k === i ? { ...y, ...x } : y)));
          return <tr key={l.symbol}>
            <td><button type="button" className={`btn mini ${sign(l) > 0 ? "buy" : "sell"}`} title="Switch sides" onClick={() => swap({ action: actionFor(l.symbol, sign(l) < 0, positions.filter((p) => p.account === account?.id)) })}>{sign(l) > 0 ? "Buy" : "Sell"}</button></td>
            <td>{legs.length > 1 ? <input className="ratio" aria-label={`Contracts of ${nameOf(l.symbol)}`} value={l.ratio} onChange={(e) => swap({ ratio: Math.min(10, Math.max(1, Math.floor(num(e.target.value) ?? 1))) })} /> : null}</td>
            <td>{day(c.expiry)} <b>{c.strike}</b> {c.right === "C" ? "call" : "put"}{l.action.endsWith("close") ? <span className="tag">closes</span> : null}</td>
            <td className="num muted">{px(q?.bid)} × {px(q?.ask)}</td><td><button type="button" className="x" aria-label="Remove leg" onClick={() => onLegs(legs.filter((_, k) => k !== i))}>×</button></td></tr>;
        })}
      </tbody></table>
      <div className="grid4">
        <label>{legs.length > 1 ? "Spreads" : "Contracts"}<input inputMode="numeric" value={qty} onChange={(e) => onQty(e.target.value)} /></label>
        <label>You<select value={debit ? "pay" : "collect"} disabled={legs.length === 1} onChange={(e) => { if (typed == null && amount != null) setTyped(amount.toFixed(2)); setPays(e.target.value === "pay"); }}><option value="pay">pay</option><option value="collect">collect</option></select></label>
        <label>Net price<input inputMode="decimal" value={typed ?? amount?.toFixed(2) ?? ""} onChange={(e) => setTyped(e.target.value)} /></label>
        <label>Good for<select value={tif} onChange={(e) => setTif(e.target.value as "day" | "gtc")}><option value="day">Day</option><option value="gtc">Until cancelled</option></select></label>
      </div>
      {m ? <div className="row gap small"><button type="button" className="chip" onClick={() => { setTyped(null); setPays(null); }}>middle {Math.abs(m.mid).toFixed(2)}</button><button type="button" className="chip" title="Buying at every ask and selling at every bid" onClick={() => use(m.now)}>fill now {Math.abs(m.now).toFixed(2)}</button>
        <span className="grow" />{net != null && n ? <span>{net >= 0 ? "You pay" : "You collect"} <b>{usd(Math.abs(net) * 100 * n)}</b></span> : null}</div> : a ? <div className="warn small">At least one leg has no live bid and ask.</div> : null}
      {err ? <div className="bad small">{err}</div> : null}
      {a?.priced ? (
        <>
          <Payoff a={a} when={when} />
          <div className="grid2">
            <label>Day: {when}<input type="range" min={0} max={Math.max(1, Math.floor(until))} value={days} onChange={(e) => setDays(+e.target.value)} /></label>
            <label>Volatility: {a.iv.toFixed(0)}% ({shift >= 0 ? "+" : ""}{shift} pts)<input type="range" min={-30} max={30} value={shift} onChange={(e) => setShift(+e.target.value)} /></label>
          </div>
          {stock ? <label className="check small"><input type="checkbox" checked={shares} onChange={(e) => setShares(e.target.checked)} />Include your {stock.qty} shares</label> : null}
          {a.no_iv.length ? <div className="warn small">No implied volatility for {a.no_iv.length} leg{a.no_iv.length > 1 ? "s" : ""}: the curve assumes 30%.</div> : null}
          <dl className="numbers">
            <div><dt>Most you can lose</dt><dd className="neg">{shares ? "see curve" : a.unlimited_loss ? "no limit" : usd(a.max_loss, 0)}</dd></div>
            <div><dt>Most you can make</dt><dd className="pos">{shares ? "see curve" : a.max_gain != null ? usd(a.max_gain, 0) : a.mixed ? "see curve" : "no limit"}</dd></div>
            <div><dt>Breaks even</dt><dd>{a.breakevens.map((b) => b.toFixed(2)).join(", ") || "—"}</dd></div>
            <div><dt title="From implied volatility, assuming prices move like a random walk. An estimate.">Chance of profit</dt><dd>{a.chance != null ? `~${Math.round(a.chance * 100)}%` : "—"}</dd></div>
            {g ? <><div><dt title="It moves like this many shares">Delta</dt><dd>{Math.round(g.delta) || 0} shares</dd></div><div><dt title="Change per day from time passing">Theta</dt><dd className={tone(g.theta)}>{usd(g.theta)}/day</dd></div>
              <div><dt title="Change in delta per $1">Gamma</dt><dd>{g.gamma.toFixed(2)}</dd></div><div><dt title="Change per point of volatility">Vega</dt><dd>{usd(g.vega)}/pt</dd></div></> : null}
          </dl>
        </>
      ) : null}
      <button type="button" className="btn primary full" disabled={!account || !n || net == null} onClick={() => desk.propose(() => api.previewOption({ account: account!.id, symbol, legs, qty: n, type: "limit", limit: net, tif }))}>Preview order</button>
    </section>
  );
}
