import { useEffect, useRef, useState } from "react";
import { api, type Account, type Depth, type Order, type Position, type Profile, type Quote } from "../api";
import type { Desk } from "../approval/Desk";
import { num, pnl, px, qty as size, tone, usd } from "../lib/format";
import { breakEven, canBreakEven } from "../lib/moves";
import { orderAt, parts, say, type Setup } from "../lib/orders";

const ROWS = 17;
const STEPS = [0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1, 5];
const usual = (p: number) => (p < 10 ? 0.01 : p < 50 ? 0.05 : p < 200 ? 0.1 : p < 500 ? 0.25 : 0.5);

/**
 * A price ladder. Click the buy or sell column of a row to stage an
 * order there; drag a resting order to another row to move it. Every click becomes a ticket in
 * the approval panel: nothing routes from here.
 */
export default function Ladder({ symbol, quote, depth, account, positions, orders, setup, onSetup, desk }: {
  symbol: string; quote?: Quote; depth: Depth | null; account?: Account; positions: Position[]; orders: Order[];
  setup: Setup; onSetup: (s: Partial<Setup>) => void; desk: Desk;
}) {
  const [step, setStep] = useState<number | null>(null);
  const [mid, setMid] = useState<number | null>(null);
  const [hover, setHover] = useState<{ side: "buy" | "sell"; row: number } | null>(null);
  const [drag, setDrag] = useState<Order | null>(null);
  const over = useRef(false);
  const [traded, setTraded] = useState<Profile | null>(null);
  useEffect(() => {        // volume traded at each price today
    let live = true;
    setTraded(null);
    const load = () => api.profile(symbol).then((x) => live && setTraded(x)).catch(() => undefined);
    load();
    const t = setInterval(load, 15_000);
    return () => { live = false; clearInterval(t); };
  }, [symbol]);

  const last = quote?.last ?? null, inc = step ?? (last ? usual(last) : 0.01);
  const at = last ? Math.round(last / inc) : null;
  useEffect(() => {        // follow the price, but never shift rows under the mouse
    if (at == null || over.current || drag) return;
    setMid((m) => (m == null || Math.abs(m - at) > ROWS / 3 ? at : m));
  }, [at, inc, drag]);
  useEffect(() => { setMid(null); }, [symbol]);
  useEffect(() => {
    const up = () => setDrag(null);
    window.addEventListener("mouseup", up);
    return () => window.removeEventListener("mouseup", up);
  }, []);

  const p = positions.find((x) => x.symbol === symbol && x.account === setup.account);
  const held = p?.qty ?? 0;
  const mine = orders.filter((o) => o.symbol === symbol && o.account === setup.account && (o.status === "working" || o.status === "pending"));
  const roll = (rows: [number, number][], fn: (x: number) => number) => {
    const m = new Map<number, number>();
    for (const [price, n] of rows) { const k = fn(+(price / inc).toFixed(6)); m.set(k, (m.get(k) ?? 0) + n); }
    return m;
  };
  const top = (price?: number, n?: number): [number, number][] => (price && n ? [[price, n]] : []);
  const bids = roll(depth?.bids ?? top(quote?.bid, quote?.bid_size), Math.floor);
  const asks = roll(depth?.asks ?? top(quote?.ask, quote?.ask_size), Math.ceil);

  const place = (side: "buy" | "sell", price: number | null) => {
    const t = orderAt(side, price, symbol, quote, held, setup);
    if (!t.qty) { desk.tell("Set a share count first."); return; }
    desk.propose(() => api.preview({ ...t, text: `ladder: ${say(t)}` }));
  };
  const drop = (row: number) => {
    const o = drag;
    setDrag(null);
    if (o && Math.round((o.stop ?? o.limit)! / inc) !== row) desk.propose(() => api.change(o.account, o.id, +(row * inc).toFixed(4), null));
  };
  const cancel = (o: Order) => desk.ask(`Cancel ${o.side.replace(/_/g, " ")} ${o.qty} ${symbol} at ${px(o.stop ?? o.limit)}${o.stop && held ? ". This removes a stop on an open position" : ""}`,
    "Cancel order", async () => { await api.cancel(o.account, o.id); return "Cancelled."; });

  const be = canBreakEven(p, last ?? undefined, orders);
  // the profile's buckets, spread evenly over the rows they cover
  const volAt = (price: number) => {
    const row = traded?.rows.find(([at]) => Math.abs(at - price) <= traded.step / 2);
    return row ? row[1] * Math.min(1, inc / traded!.step) : 0;
  };
  const open = p?.avg && last ? (last - p.avg) * held : null;
  const center = mid ?? at;
  const seen = (m: Map<number, number>) => [...m].filter(([k]) => center != null && Math.abs(k - center) <= ROWS / 2).map(([, n]) => n);
  const most = Math.max(1, ...seen(bids), ...seen(asks));

  return (
    <div className="ladder">
      <div className="grid2">
        <label>Shares<input aria-label="Ladder shares" inputMode="numeric" value={setup.qty} onChange={(e) => onSetup({ qty: e.target.value })} /></label>
        <label>Good for<select value={setup.tif} onChange={(e) => onSetup({ tif: e.target.value as Setup["tif"] })}><option value="day">Day</option><option value="gtc">Until cancelled</option><option value="close">At the close</option></select></label>
        <label>Stop from entry<input placeholder="2% or 1.50" value={setup.stop} onChange={(e) => onSetup({ stop: e.target.value })} /></label>
        <label title="Up to three, separated by commas. The size is split across them.">Targets from entry<input placeholder="2%, 4%, 6%" value={setup.target} onChange={(e) => onSetup({ target: e.target.value })} /></label>
      </div>
      <div className="row gap small-btns">
        {[1, 10, 100].map((n) => <button key={n} type="button" className="chip" onClick={() => onSetup({ qty: String((num(setup.qty) ?? 0) + n) })}>+{n}</button>)}
        <button type="button" className="chip" onClick={() => onSetup({ qty: "" })}>Clear</button>
        <span className="grow" />
        {parts(setup.target).length > 1 ? <span className="muted small">{parts(setup.target).length} exits ·</span> : null}
        <span className="muted small">spread {quote?.bid && quote.ask ? px(quote.ask - quote.bid) : "—"}</span>
      </div>
      <div className="pos-line">
        {held ? <><span>{held > 0 ? "Long" : "Short"} {Math.abs(held)} @ {px(p!.avg)}</span><span className={open != null && open < 0 ? "neg" : "pos"}>{usd(open)}</span></> :
          <span className="muted">Flat in {account?.label ?? setup.account}</span>}
      </div>
      <div className="grid2 tight">
        <button type="button" className="btn buy" onClick={() => place("buy", null)}>{held < 0 ? "Cover" : "Buy"} market</button>
        <button type="button" className="btn sell" onClick={() => place("sell", null)}>{held > 0 ? "Sell" : "Short"} market</button>
        <button type="button" className="btn" disabled={!quote?.bid} onClick={() => place("buy", quote!.bid!)}>Join bid {px(quote?.bid)}</button>
        <button type="button" className="btn" disabled={!quote?.ask} onClick={() => place("sell", quote!.ask!)}>Join ask {px(quote?.ask)}</button>
        <button type="button" className="btn outline" disabled={!held} onClick={() => desk.propose(() => api.flatten(setup.account, symbol))}>Flatten</button>
        <button type="button" className="btn outline" disabled={!mine.length} onClick={() => desk.ask(`Cancel every resting ${symbol} order (${mine.length})${held ? ". Any stop goes too" : ""}`, "Cancel all",
          async () => `Cancelled ${(await api.cancelAll(setup.account, symbol)).cancelled}.`)}>Cancel all</button>
      </div>

      {be ? <button type="button" className="btn full" onClick={() => breakEven(desk, p!, be)}>Move stop {px(be.stop)} to break-even {px(p!.avg)}</button> : null}

      <div className={`ladder-rows ${held ? "held" : ""}`} onMouseEnter={() => { over.current = true; }} onMouseLeave={() => { over.current = false; setHover(null); }}>
        <div className="lrow head"><span title="Volume traded near this price today, estimated from one-minute bars">Vol</span><span>Buy</span><span>Bid</span><span>Price</span><span>Ask</span><span>Sell</span>{held ? <span title="Your profit if the price were here">P/L</span> : null}</div>
        {center == null ? <div className="muted pad">No price for {symbol} yet.</div> : Array.from({ length: ROWS }, (_, i) => center + (ROWS - 1) / 2 - i).filter((r) => r > 0).map((row) => {
          const price = +(row * inc).toFixed(4), bid = bids.get(row), ask = asks.get(row);
          const here = (side: "buy" | "sell") => mine.filter((o) => Math.round((o.stop ?? o.limit ?? 0) / inc) === row && (o.side === "buy" || o.side === "buy_to_cover") === (side === "buy"));
          const cell = (side: "buy" | "sell") => (
            <div className={`cell ${side} ${hover?.row === row && (drag || hover.side === side) ? "hot" : ""}`} role="button" aria-label={`${side} at ${price}`}
              onMouseEnter={() => setHover({ side, row })} onMouseUp={() => { if (drag) drop(row); }} onClick={() => { if (!drag) place(side, price); }}>
              {here(side).map((o) => (
                <span key={o.id} className={`resting ${drag?.id === o.id ? "ghost" : ""} ${o.status === "pending" ? "pending" : ""}`} title={o.status === "pending" ? "Waits for its parent to fill" : "Drag to move"}
                  onMouseDown={(e) => { if (o.cancelable && o.status === "working") { e.preventDefault(); setDrag(o); } }} onClick={(e) => e.stopPropagation()}>
                  {o.qty} {o.stop ? "stp" : "lmt"}
                  {o.cancelable ? <button type="button" aria-label="Cancel this order" onMouseDown={(e) => e.stopPropagation()} onClick={() => cancel(o)}>×</button> : null}
                </span>
              ))}
            </div>
          );
          const bar = (n: number | undefined, side: "buy" | "sell") => (
            <div className="depth" onMouseEnter={() => setHover({ side, row })} onMouseUp={() => { if (drag) drop(row); }} onClick={() => { if (!drag) place(side, price); }}>
              {n ? <span className={`fill ${side}`} style={{ width: `${Math.max(6, (n / most) * 100)}%` }} /> : null}
              <span className="n">{n ? size(n) : ""}</span>
            </div>
          );
          const isAvg = p?.avg && Math.round(p.avg / inc) === row;
          return (
            <div key={row} className="lrow">
              <div className="traded">{size(Math.round(volAt(price)))}</div>
              {cell("buy")}{bar(bid, "buy")}
              <div className={`price ${row === at ? "last" : ""} ${isAvg ? "avg" : ""}`} title={isAvg ? "Your average cost" : undefined}>{px(price)}</div>
              {bar(ask, "sell")}{cell("sell")}
              {held && p?.avg ? <div className={`rowpl ${tone((price - p.avg) * held)}`}>{pnl((price - p.avg) * held).replace("$", "")}</div> : null}
            </div>
          );
        })}
        <div className="ladder-hint">
          {drag && hover ? `Move to ${px(hover.row * inc)}` : hover ? say(orderAt(hover.side, +(hover.row * inc).toFixed(4), symbol, quote, held, setup)) : depth ? "Depth from the broker" : "Top of book only"}
        </div>
      </div>
      <div className="row gap small">
        <label className="row gap">Rows of<select value={inc} onChange={(e) => { setStep(+e.target.value); setMid(null); }}>{STEPS.map((s) => <option key={s} value={s}>{s.toFixed(2)}</option>)}</select></label>
        <button type="button" className="chip" onClick={() => setMid(at)}>Center</button>
        <span className="grow" />
        <label className="row gap"><input type="checkbox" checked={setup.ext} onChange={(e) => onSetup({ ext: e.target.checked })} />Extended hours</label>
      </div>
    </div>
  );
}
