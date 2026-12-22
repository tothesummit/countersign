import { useRef, useState } from "react";
import type { Analysis } from "../api";
import { pnl, px } from "../lib/format";

const W = 430, H = 210, PAD = 18;

/** Profit and loss against the stock's price: at the first expiry, and on the chosen day. */
export default function Payoff({ a, when }: { a: Analysis; when: string }) {
  const svg = useRef<SVGSVGElement>(null);
  const [at, setAt] = useState<number | null>(null);
  const pts = a.points, lo = pts[0][0], hi = pts[pts.length - 1][0];
  const top = Math.max(0, ...pts.map((p) => Math.max(p[1], p[2]))), low = Math.min(0, ...pts.map((p) => Math.min(p[1], p[2])));
  const x = (s: number) => ((s - lo) / (hi - lo)) * W, y = (v: number) => PAD + ((top - v) / (top - low || 1)) * (H - 2 * PAD);
  const path = (k: 1 | 2, clip?: (v: number) => number) => pts.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)} ${y(clip ? clip(p[k]) : p[k]).toFixed(1)}`).join("");
  const spot = at ?? a.spot, here = pts.reduce((b, p) => (Math.abs(p[0] - spot) < Math.abs(b[0] - spot) ? p : b));
  const inside = (s: number) => s >= lo && s <= hi;
  return (
    <figure className="payoff">
      <figcaption className="row gap small">
        <span className="mono">{a.mixed ? "First leg's expiry" : "At expiry"} <b className={here[2] < 0 ? "neg" : "pos"}>{pnl(here[2])}</b></span>
        <span className="mono"><i className="key" />{when} <b className={here[1] < 0 ? "neg" : "pos"}>{pnl(here[1])}</b></span>
        <span className="grow" /><span className="muted mono">stock at {px(here[0])} ({((here[0] / a.spot - 1) * 100).toFixed(1)}%)</span>
      </figcaption>
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Profit and loss by stock price"
        onMouseMove={(e) => { const r = svg.current!.getBoundingClientRect(); setAt(lo + ((e.clientX - r.left) / r.width) * (hi - lo)); }} onMouseLeave={() => setAt(null)}>
        <rect x={x(Math.max(lo, a.one_sd[0]))} width={Math.max(0, x(Math.min(hi, a.one_sd[1])) - x(Math.max(lo, a.one_sd[0])))} y="0" height={H} fill="rgba(154,164,178,.07)"><title>About two chances in three the stock ends inside this band, by its implied volatility</title></rect>
        <path d={`${path(2, (v) => Math.max(0, v))}L${W} ${y(0)}L0 ${y(0)}Z`} fill="rgba(47,191,113,.16)" />
        <path d={`${path(2, (v) => Math.min(0, v))}L${W} ${y(0)}L0 ${y(0)}Z`} fill="rgba(239,83,80,.16)" />
        <line x1="0" x2={W} y1={y(0)} y2={y(0)} stroke="#3a4150" />
        <line x1={x(a.spot)} x2={x(a.spot)} y1="0" y2={H} stroke="#677180" strokeDasharray="3 3" />
        <path d={path(1)} fill="none" stroke="#5b9dff" strokeWidth="1.75" /><path d={path(2)} fill="none" stroke="#e6e9ee" strokeWidth="1.75" />
        {a.breakevens.filter(inside).map((b) => <g key={b}><circle cx={x(b)} cy={y(0)} r="3.5" fill="#0b0d10" stroke="#e6e9ee" strokeWidth="1.5" /><text x={x(b)} y={y(0) - 8} textAnchor="middle">{b.toFixed(2)}</text></g>)}
        {at != null ? <g><line x1={x(here[0])} x2={x(here[0])} y1="0" y2={H} stroke="#9aa4b2" /><circle cx={x(here[0])} cy={y(here[1])} r="3" fill="#5b9dff" /><circle cx={x(here[0])} cy={y(here[2])} r="3" fill="#e6e9ee" /></g> : null}
        <text x="4" y={H - 4}>{px(lo)}</text><text x={W - 4} y={H - 4} textAnchor="end">{px(hi)}</text><text x={x(a.spot)} y={H - 4} textAnchor="middle">now {px(a.spot)}</text>
      </svg>
    </figure>
  );
}
