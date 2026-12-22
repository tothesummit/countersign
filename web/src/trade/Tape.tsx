import { useEffect, useRef, useState } from "react";
import type { Quote } from "../api";
import { clock, px, qty } from "../lib/format";

interface Print { id: number; at: number; price: number; size: number; side: "ask" | "bid" | "mid" }
const KEEP = 150, BIG = 5;

/**
 * Time and sales, rebuilt from quote updates: each rise in the day's volume is one line, placed
 * against the bid and ask it traded into. Prints that land between two updates arrive as one.
 */
export default function Tape({ symbol, quote }: { symbol: string; quote?: Quote }) {
  const [rows, setRows] = useState<Print[]>([]);
  const before = useRef<{ symbol: string; q: Quote } | null>(null), id = useRef(0);
  useEffect(() => { setRows([]); before.current = null; }, [symbol]);
  useEffect(() => {
    if (!quote?.last || quote.volume == null || quote.symbol !== symbol) return;
    const was = before.current;
    before.current = { symbol, q: quote };
    if (!was || was.symbol !== symbol || was.q.volume == null) return;
    const size = quote.volume - was.q.volume, price = quote.last;
    if (size <= 0) return;
    const side = was.q.ask && price >= was.q.ask ? "ask" : was.q.bid && price <= was.q.bid ? "bid" : "mid";
    setRows((r) => [{ id: ++id.current, at: Date.now() / 1000, price, size, side } as Print, ...r].slice(0, KEEP));
  }, [quote, symbol]);

  const sizes = rows.map((r) => r.size).sort((a, b) => a - b), usual = sizes[Math.floor(sizes.length / 2)] ?? 0;
  const at = (s: Print["side"]) => rows.filter((r) => r.side === s).reduce((t, r) => t + r.size, 0), ask = at("ask"), bid = at("bid");
  return (
    <div className="tape">
      <div className="row gap small"><span className="grow muted">Built from quote updates, not the full exchange tape.</span></div>
      <div className="lean" title="Share of volume that traded at the ask against the bid"><span style={{ width: `${ask + bid ? (ask / (ask + bid)) * 100 : 50}%` }} /></div>
      <div className="row small"><span className="pos grow">{ask + bid ? Math.round((ask / (ask + bid)) * 100) : "—"}% at the ask</span><span className="neg">{ask + bid ? Math.round((bid / (ask + bid)) * 100) : "—"}% at the bid</span></div>
      <table className="wl"><tbody>
        {rows.map((r) => <tr key={r.id} className={r.size >= usual * BIG && rows.length > 10 ? "big-print" : ""}><td className="muted mono">{clock(r.at)}</td>
          <td className={`num ${r.side === "ask" ? "pos" : r.side === "bid" ? "neg" : ""}`}>{px(r.price)}</td><td className="num">{qty(r.size)}</td></tr>)}
        {!rows.length ? <tr><td className="muted small">Waiting for {symbol} to trade.</td></tr> : null}
      </tbody></table>
    </div>
  );
}
