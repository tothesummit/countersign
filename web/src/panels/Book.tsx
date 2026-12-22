import { useState } from "react";
import { api, type Account, type Order, type Position, type Quote } from "../api";
import type { Desk } from "../approval/Desk";
import { clock, num, pct, pnl, px, sideWord, tone, usd } from "../lib/format";
import { breakEven, canBreakEven, protect, stopFor } from "../lib/moves";
import { nameOf } from "../lib/options";

export const orderName = (o: Order) => (o.desc ? `${o.qty} ${o.desc}` : `${sideWord(o.side)} ${o.qty} ${o.symbol}`);
const priced = (o: Order) => (o.legs.length ? (o.limit == null ? "market" : `${o.limit < 0 ? "collect" : "pay"} ${px(Math.abs(o.limit))}`)
  : o.type === "market" ? "market" : [o.stop != null ? `stop ${px(o.stop)}` : "", o.limit != null ? `limit ${px(o.limit)}` : ""].filter(Boolean).join(" "));

/** Positions, working orders and today's ended ones, for the selected account. */
export default function Book({ account, positions, orders, quotes, onPick, desk }: {
  account?: Account; positions: Position[]; orders: Order[]; quotes: Record<string, Quote>; onPick: (s: string) => void; desk: Desk;
}) {
  const [edit, setEdit] = useState<{ id: string; price: string; qty: string } | null>(null);
  const [guard, setGuard] = useState<{ symbol: string; target: string; stop: string } | null>(null);
  const mine = positions.filter((p) => p.account === account?.id);
  const here = orders.filter((o) => o.account === account?.id);
  const working = here.filter((o) => o.status === "working" || o.status === "pending"), done = here.filter((o) => !working.includes(o));
  const cancel = (o: Order) => desk.ask(`Cancel ${orderName(o)} ${priced(o)}`, "Cancel order", async () => { await api.cancel(o.account, o.id); return "Cancelled."; });
  const change = (o: Order) => {
    const was = o.stop ?? o.limit, v = parseFloat(edit!.price), n = num(edit!.qty);
    const price = Number.isFinite(v) && v !== was ? v : null, qty = n && n !== o.qty ? Math.floor(n) : null;
    if (price == null && !qty) { setEdit(null); return; }
    desk.propose(() => api.change(o.account, o.id, price, qty)); setEdit(null);
  };
  return (
    <div className="book">
      <div className="book-sum small">
        <span><i>Value</i>{usd(account?.value)}</span><span><i>Day</i><b className={tone(account?.day_pnl)}>{usd(account?.day_pnl)}</b></span>
        <span><i>Cash</i>{usd(account?.cash)}</span><span><i>Buying power</i>{usd(account?.buying_power)}</span>{account?.paper ? <span className="tag">paper</span> : null}
      </div>
      <div className="book-cols">
        <div><table className="wl">
          <thead><tr><th>Position</th><th>Size</th><th>Cost</th><th>Last</th><th>Open P/L</th><th>%</th><th>Day</th><th>Stop</th><th /></tr></thead>
          <tbody>
            {mine.map((p) => {
              const opt = p.asset === "option", last = opt ? p.price : quotes[p.symbol]?.last ?? p.price, mult = opt ? 100 : 1;
              const open = last != null && p.avg ? (last - p.avg) * p.qty * mult : null, stop = stopFor(p, orders), be = canBreakEven(p, last ?? undefined, orders);
              return [
                <tr key={p.symbol} onClick={() => onPick(p.underlying ?? p.symbol)}>
                  <td className="sym">{opt ? `${p.underlying} ${nameOf(p.symbol)}` : p.symbol}</td><td className="num">{p.qty}</td><td className="num">{px(p.avg)}</td><td className="num">{px(last)}</td>
                  <td className={`num ${tone(open)}`}>{pnl(open)}</td><td className={`num ${tone(open)}`}>{open != null ? pct((open / Math.abs(p.avg! * p.qty * mult)) * 100, 1) : "—"}</td><td className={`num ${tone(p.day_pnl)}`}>{pnl(p.day_pnl)}</td>
                  <td className="num">{opt ? "" : stop ? <span title={`Covers ${stop.qty} of ${Math.abs(p.qty)}`}>{px(stop.stop)}{stop.qty < Math.abs(p.qty) ? " part" : ""}</span> : <span className="warn">none</span>}</td>
                  <td className="acts" onClick={(e) => e.stopPropagation()}>{opt ? null : <>
                    {be ? <button type="button" className="link small" onClick={() => breakEven(desk, p, be)}>break-even</button> : null}
                    <button type="button" className="link small" onClick={() => setGuard(guard?.symbol === p.symbol ? null : { symbol: p.symbol, target: "", stop: "" })}>protect</button>
                    <button type="button" className="link small" onClick={() => desk.propose(() => api.flatten(p.account, p.symbol))}>close</button></>}</td>
                </tr>,
                guard?.symbol === p.symbol && !opt ? <tr key="g" className="inline"><td colSpan={9}><div className="row gap small"><span>Close {Math.abs(p.qty)} at a target or a stop, whichever comes first:</span>
                  <input autoFocus aria-label="Target" inputMode="decimal" placeholder="target" value={guard.target} onChange={(e) => setGuard({ ...guard, target: e.target.value })} />
                  <input aria-label="Stop" inputMode="decimal" placeholder="stop" value={guard.stop} onChange={(e) => setGuard({ ...guard, stop: e.target.value })} />
                  <button type="button" className="chip" disabled={!num(guard.target) || !num(guard.stop)} onClick={() => { desk.propose(() => api.preview(protect(p, Math.abs(p.qty), num(guard.target)!, num(guard.stop)!))); setGuard(null); }}>Preview</button>
                  {stop ? <span className="warn">A stop already rests at {px(stop.stop)}: cancel it first or both could sell.</span> : null}</div></td></tr> : null,
              ];
            })}
            {!mine.length ? <tr><td className="muted small" colSpan={9}>No positions.</td></tr> : null}
          </tbody>
        </table></div>
        <div><table className="wl">
          <thead><tr><th>Orders · {working.length} working</th><th>Price</th><th /><th /></tr></thead>
          <tbody>
            {working.map((o) => (
              <tr key={o.id} onClick={() => onPick(o.symbol)}>
                <td className="sym">{orderName(o)}</td>
                {edit?.id === o.id ? <td colSpan={2} onClick={(e) => e.stopPropagation()}><form className="row gap" onSubmit={(e) => { e.preventDefault(); change(o); }}>
                  <input autoFocus aria-label="New price" value={edit.price} onChange={(e) => setEdit({ ...edit, price: e.target.value })} /><input aria-label="New size" value={edit.qty} onChange={(e) => setEdit({ ...edit, qty: e.target.value })} />
                  <button type="submit" className="chip">Preview</button></form></td>
                  : <><td className="num">{priced(o)}</td><td className="muted small">{o.status === "pending" ? "waits for entry" : o.group ? `pair · ${o.tif}` : o.tif}</td></>}
                <td className="acts" onClick={(e) => e.stopPropagation()}>{o.cancelable ? <>{o.type !== "market" && o.type !== "trailing_stop" && o.status === "working" ? <button type="button" className="link small" onClick={() => setEdit(edit?.id === o.id ? null : { id: o.id, price: String(o.stop ?? o.limit ?? ""), qty: String(o.qty) })}>change</button> : null}
                  <button type="button" className="x" aria-label={`Cancel ${orderName(o)}`} onClick={() => cancel(o)}>×</button></> : null}</td>
              </tr>
            ))}
            {done.slice(0, 40).map((o) => (
              <tr key={o.id} className="done" onClick={() => onPick(o.symbol)}>
                <td className="sym">{orderName(o)}</td><td className="num">{o.fill_price != null ? `@ ${px(Math.abs(o.fill_price))}` : ""}</td>
                <td className={`small ${o.status === "rejected" ? "neg" : ""}`} title={o.why ?? ""}>{o.status}</td><td className="small mono">{clock(o.entered)}</td>
              </tr>
            ))}
            {!working.length && !done.length ? <tr><td className="muted small">No orders today.</td></tr> : null}
          </tbody>
        </table></div>
      </div>
    </div>
  );
}
