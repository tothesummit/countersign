import { useEffect, useState } from "react";
import { api, type Account, type Book, type BookRow } from "../api";
import type { Desk } from "../approval/Desk";
import { SYMBOL, pct, pnl, px, tone, usd } from "../lib/format";
import { close, nameOf, roll } from "../lib/options";
import { useStored } from "../lib/stored";
import type { Draft } from "./Options";

const one = (v: number | null, d = 0) => (v == null ? "—" : v.toFixed(d));

/** Every position with its greeks, and the whole book restated in shares of one index. */
export default function Portfolio({ account, desk, version, onPick, onDraft }: { account?: Account; desk: Desk; version: number; onPick: (s: string) => void; onDraft: (d: Draft) => void }) {
  const [index, setIndex] = useStored("cs.index", "SPY");
  const [move, setMove] = useState(-1);
  const [b, setB] = useState<Book | null>(null);
  const [err, setErr] = useState("");
  const id = account?.id;
  useEffect(() => {
    if (!id) return;
    let live = true;
    const load = () => api.book(id, index).then((x) => { if (live) { setB(x); setErr(""); } }).catch((e) => live && setErr(e.message));
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 5000);
    return () => { live = false; clearInterval(t); };
  }, [id, index, version]);

  const groups = new Map<string, BookRow[]>();
  for (const r of b?.rows ?? []) groups.set(r.underlying, [...(groups.get(r.underlying) ?? []), r]);
  const send = async (r: BookRow, how: "close" | "roll") => {
    try { onDraft({ symbol: r.underlying, qty: String(Math.abs(r.qty)), legs: how === "close" ? [close(r)] : await roll(r) }); } catch (e) { desk.tell((e as Error).message); }
  };
  const sum = (rows: BookRow[], k: "open_pnl" | "day_pnl" | "value" | "theta" | "vega" | "delta" | "index_delta") => rows.reduce((t, r) => t + (r[k] ?? 0), 0);
  const t = b?.total, swing = t && b?.index_price ? (t.index_delta * b.index_price * move) / 100 : null;
  return (
    <div className="portfolio">
      {err ? <div className="bad pad">{err}</div> : null}
      <div className="tiles">
        <div><i>Open P/L</i><b className={tone(t?.open_pnl)}>{pnl(t?.open_pnl)}</b></div><div><i>Day</i><b className={tone(t?.day_pnl)}>{pnl(t?.day_pnl)}</b></div>
        <div><i>Time, per day</i><b className={tone(t?.theta)}>{t ? usd(t.theta) : "—"}</b></div><div><i>Per point of volatility</i><b>{t ? usd(t.vega) : "—"}</b></div>
        <div><i>Moves like <input className="idx" aria-label="Index" defaultValue={index} onBlur={(e) => { const v = e.target.value.trim().toUpperCase(); if (SYMBOL.test(v)) setIndex(v); }} onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} /> shares</i><b>{t ? one(t.index_delta) : "—"}</b></div>
        <div><i>If {index} moves <select aria-label="Index move" value={move} onChange={(e) => setMove(+e.target.value)}>{[-5, -3, -1, 1, 3, 5].map((m) => <option key={m} value={m}>{m > 0 ? "+" : ""}{m}%</option>)}</select></i><b className={tone(swing)}>{pnl(swing)}</b></div>
      </div>
      {b?.missing.length ? <p className="warn small pad-x">Not counted in index shares, for want of a price, a volatility or a year of history: {b.missing.map((s) => (s.length > 12 ? nameOf(s) : s)).join(", ")}.</p> : null}
      <table className="wl">
        <thead><tr><th>Position</th><th>Size</th><th>Cost</th><th>Last</th><th>Value</th><th>Open P/L</th><th>%</th><th>Day</th><th title="Moves like this many shares of its own stock">Delta</th><th>Theta</th><th>Vega</th><th>IV</th><th title="A year of daily returns against the index">Beta</th><th>{index} shares</th><th /></tr></thead>
        <tbody>
          {[...groups].map(([u, rows]) => [
            rows.length > 1 ? <tr key={u} className="group" onClick={() => onPick(u)}><td className="sym">{u}</td><td colSpan={3} /><td className="num">{usd(sum(rows, "value"), 0)}</td><td className={`num ${tone(sum(rows, "open_pnl"))}`}>{pnl(sum(rows, "open_pnl"))}</td><td /><td className={`num ${tone(sum(rows, "day_pnl"))}`}>{pnl(sum(rows, "day_pnl"))}</td>
              <td className="num">{one(sum(rows, "delta"))}</td><td className="num">{usd(sum(rows, "theta"))}</td><td className="num">{usd(sum(rows, "vega"))}</td><td colSpan={2} /><td className="num">{one(sum(rows, "index_delta"), 1)}</td><td /></tr> : null,
            ...rows.map((r) => (
              <tr key={r.symbol} onClick={() => onPick(r.underlying)}>
                <td className={rows.length > 1 ? "under" : "sym"}>{r.asset === "option" ? `${rows.length > 1 ? "" : `${r.underlying} `}${nameOf(r.symbol)}` : rows.length > 1 ? "shares" : r.symbol}</td>
                <td className="num">{r.qty}</td><td className="num">{px(r.avg)}</td><td className="num">{px(r.price)}</td><td className="num">{usd(r.value, 0)}</td>
                <td className={`num ${tone(r.open_pnl)}`}>{pnl(r.open_pnl)}</td><td className={`num ${tone(r.open_pct)}`}>{pct(r.open_pct, 1)}</td><td className={`num ${tone(r.day_pnl)}`}>{pnl(r.day_pnl)}</td>
                <td className="num">{one(r.delta)}</td><td className="num">{r.theta ? usd(r.theta) : "—"}</td><td className="num">{r.vega ? usd(r.vega) : "—"}</td><td className="num">{r.iv ? `${(r.iv * 100).toFixed(0)}%` : "—"}</td><td className="num">{one(r.beta, 2)}</td><td className="num">{one(r.index_delta, 1)}</td>
                <td className="acts" onClick={(e) => e.stopPropagation()}>{r.asset === "option" ? <><button type="button" className="link small" onClick={() => send(r, "close")}>close</button><button type="button" className="link small" title="Close it and open the same strike about a month later, as one order" onClick={() => send(r, "roll")}>roll</button></>
                  : <button type="button" className="link small" onClick={() => desk.propose(() => api.flatten(r.account, r.symbol))}>close</button>}</td>
              </tr>
            )),
          ])}
          {b && !b.rows.length ? <tr><td className="muted" colSpan={15}>No positions in this account.</td></tr> : null}
        </tbody>
      </table>
      <p className="muted small pad-x">Greeks come from the broker's implied volatility and Black-Scholes. Beta looks back a year and drifts: treat the index line as a rough guide, not a hedge ratio.</p>
    </div>
  );
}
