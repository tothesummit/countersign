import type { IChartApi, ISeriesApi, ISeriesPrimitive, SeriesAttachedParameter, SeriesType, Time } from "lightweight-charts";
import type { Bar, Profile } from "../api";

export type Tool = "hline" | "vline" | "trend" | "ray" | "arrow" | "channel" | "fork" | "fib" | "ext" | "box" | "measure" | "plan" | "avwap" | "note";
export interface Point { t: Bar["time"]; p: number }
export interface Drawing { id: string; kind: Tool; pts: Point[]; text?: string; color?: string }
export const NEEDS: Record<Tool, number> = { hline: 1, vline: 1, trend: 2, ray: 2, arrow: 2, channel: 3, fork: 3, fib: 2, ext: 3, box: 2, measure: 2, plan: 3, avwap: 1, note: 1 };
const FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1], EXT = [0, 0.618, 1, 1.272, 1.618, 2.618];
export const tick = (p: number) => +p.toFixed(p < 1 ? 4 : 2);
export const seconds = (t: Bar["time"]) => (typeof t === "number" ? t : Date.parse(`${t}T00:00:00Z`) / 1000);

type Seg = [number, number, number, number];

/** Everything drawn by hand, plus volume by price, painted with the chart so it never lags a zoom. */
export class Overlay implements ISeriesPrimitive<Time> {
  drawings: Drawing[] = [];
  picked: string | null = null;
  profile: Profile | null = null;
  private bars: Bar[] = [];
  private times: number[] = [];
  private chart: IChartApi | null = null;
  private series: ISeriesApi<SeriesType> | null = null;
  private update: () => void = () => undefined;

  attached(p: SeriesAttachedParameter<Time>) { this.chart = p.chart as IChartApi; this.series = p.series; this.update = p.requestUpdate; }
  detached() { this.chart = this.series = null; }
  set(next: Partial<Pick<Overlay, "drawings" | "picked" | "profile">> & { bars?: Bar[] }) {
    const { bars, ...rest } = next;
    if (bars) { this.bars = bars; this.times = bars.map((b) => seconds(b.time)); }
    Object.assign(this, rest);
    this.update();
  }

  /** A point's place on screen: the bar at or just before its time, so a drawing survives a change of interval. */
  private index(t: Point["t"]): number {
    const want = seconds(t);
    let lo = 0, hi = this.times.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (this.times[m] <= want) lo = m; else hi = m - 1; }
    return lo;
  }
  xy(pt: Point): [number, number] | null {
    const lo = this.index(pt.t), x = this.chart?.timeScale().logicalToCoordinate(lo as never), y = this.series?.priceToCoordinate(pt.p);
    return x == null || y == null ? null : [x, y];
  }

  /** The nearest bar and price to a place on screen. */
  point(x: number, y: number): Point | null {
    const i = this.chart?.timeScale().coordinateToLogical(x), p = this.series?.coordinateToPrice(y);
    return i == null || p == null || !this.bars.length ? null : { t: this.bars[Math.max(0, Math.min(this.bars.length - 1, Math.round(i)))].time, p: tick(p) };
  }

  /** Average price paid since one bar, by volume. */
  private anchored(d: Drawing, w: number): Seg[] {
    const out: Seg[] = [];
    let pv = 0, vol = 0, was: [number, number] | null = null;
    for (let i = this.index(d.pts[0].t); i < this.bars.length; i++) {
      const b = this.bars[i];
      pv += ((b.high + b.low + b.close) / 3) * b.volume; vol += b.volume;
      const x = this.chart?.timeScale().logicalToCoordinate(i as never), y = vol ? this.series?.priceToCoordinate(pv / vol) : null;
      if (x == null || y == null) continue;
      if (x > w) break;
      if (was && x >= 0) out.push([...was, x, y]);
      was = [x, y];
    }
    return out;
  }

  /** The strokes a drawing is made of; hit-testing uses the same ones. */
  private strokes(d: Drawing, w: number, h: number): Seg[] {
    const at = d.pts.map((p) => this.xy(p));
    if (at.some((p) => !p)) return [];
    const [a, b, c] = at as [number, number][];
    const extend = (p: [number, number], q: [number, number]): Seg => {
      if (q[0] === p[0]) return [...p, ...q];
      const x = q[0] > p[0] ? w : 0;
      return [...p, x, p[1] + ((q[1] - p[1]) * (x - p[0])) / (q[0] - p[0])];
    };
    const level = (p: number, x: number): Seg[] => { const y = this.series!.priceToCoordinate(p); return y == null ? [] : [[x, y, w, y]]; };
    switch (d.kind) {
      case "vline": return [[a[0], 0, a[0], h]];
      case "arrow": return [[...a, ...b]];
      case "fork": { const m: [number, number] = [(b[0] + c[0]) / 2, (b[1] + c[1]) / 2], dx = m[0] - a[0], dy = m[1] - a[1]; return [extend(a, m), [...b, ...c], extend(b, [b[0] + dx, b[1] + dy]), extend(c, [c[0] + dx, c[1] + dy])]; }
      case "ext": return EXT.flatMap((f) => level(d.pts[2].p + (d.pts[1].p - d.pts[0].p) * f, c[0]));
      case "plan": { const x = Math.max(b[0], c[0], a[0] + 90); return [[a[0], a[1], x, a[1]], [a[0], b[1], x, b[1]], [a[0], c[1], x, c[1]]]; }
      case "avwap": return this.anchored(d, w);
      case "hline": return [[0, a[1], w, a[1]]];
      case "trend": return [[...a, ...b]];
      case "ray": return [extend(a, b)];
      case "channel": { const dy = c[1] - (a[1] + ((b[1] - a[1]) * (c[0] - a[0])) / (b[0] - a[0] || 1)); return [[...a, ...b], [a[0], a[1] + dy, b[0], b[1] + dy]]; }
      case "measure":
      case "box": return [[a[0], a[1], b[0], a[1]], [b[0], a[1], b[0], b[1]], [b[0], b[1], a[0], b[1]], [a[0], b[1], a[0], a[1]]];
      case "fib": return FIB.flatMap((f) => { const y = this.series!.priceToCoordinate(d.pts[1].p + (d.pts[0].p - d.pts[1].p) * f); return y == null ? [] : [[Math.min(a[0], b[0]), y, w, y] as Seg]; });
      case "note": return [[a[0], a[1], a[0] + 60, a[1]]];
    }
  }

  hit(x: number, y: number, w: number, h: number): string | null {
    const far = ([x1, y1, x2, y2]: Seg) => {
      const l = (x2 - x1) ** 2 + (y2 - y1) ** 2, t = l ? Math.max(0, Math.min(1, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / l)) : 0;
      return Math.hypot(x - x1 - t * (x2 - x1), y - y1 - t * (y2 - y1));
    };
    return this.drawings.find((d) => this.strokes(d, w, h).some((s) => far(s) < 6))?.id ?? null;
  }

  paneViews() {
    return [{ zOrder: () => "top" as const, renderer: () => ({ draw: (target: { useMediaCoordinateSpace: (f: (s: { context: CanvasRenderingContext2D; mediaSize: { width: number; height: number } }) => void) => void }) =>
      target.useMediaCoordinateSpace(({ context: g, mediaSize: { width: w, height: h } }) => this.paint(g, w, h)) }) }];
  }

  private paint(g: CanvasRenderingContext2D, w: number, h: number) {
    const v = this.profile, s = this.series;
    if (!s) return;
    if (v?.rows.length) {
      const most = Math.max(...v.rows.map((r) => r[1]));
      for (const [p, n] of v.rows) {
        const y1 = s.priceToCoordinate(p + v.step / 2), y2 = s.priceToCoordinate(p - v.step / 2);
        if (y1 == null || y2 == null) continue;
        const inside = p >= v.low! && p <= v.high!, long = (n / most) * w * 0.22;
        g.fillStyle = p === v.peak ? "rgba(227,179,65,.55)" : inside ? "rgba(91,157,255,.28)" : "rgba(154,164,178,.16)";
        g.fillRect(w - long, y1 + 0.5, long, Math.max(1, y2 - y1 - 1));
      }
    }
    g.font = "11px ui-monospace, Menlo, monospace";
    for (const d of this.drawings) {
      const on = d.id === this.picked, segs = this.strokes(d, w, h);
      if (!segs.length) continue;
      g.strokeStyle = g.fillStyle = d.color ?? "#e3b341";
      g.lineWidth = on ? 2.5 : 1.5;
      if (on) for (const p of d.pts) { const q = this.xy(p); if (q) { g.beginPath(); g.arc(q[0], q[1], 4, 0, 7); g.fill(); } }
      if (d.kind === "note") { g.fillText(d.text ?? "", segs[0][0] + 4, segs[0][1] - 4); g.beginPath(); g.arc(segs[0][0], segs[0][1], 2.5, 0, 7); g.fill(); continue; }
      g.beginPath();
      for (const [x1, y1, x2, y2] of segs) { g.moveTo(x1, y1); g.lineTo(x2, y2); }
      g.stroke();
      const [q1] = segs, up = d.pts.length > 1 && d.pts[1].p >= d.pts[0].p;
      if (d.kind === "arrow") { const t = Math.atan2(q1[3] - q1[1], q1[2] - q1[0]); g.beginPath(); g.moveTo(q1[2], q1[3]); for (const s of [-0.45, 0.45]) g.lineTo(q1[2] - 11 * Math.cos(t + s), q1[3] - 11 * Math.sin(t + s)); g.fill(); }
      if (d.kind === "avwap") g.fillText("VWAP from here", q1[0] + 4, q1[1] - 6);
      if (d.kind === "measure") {
        const [p, q] = d.pts, n = Math.abs(this.index(q.t) - this.index(p.t)), move = q.p - p.p;
        g.fillText(`${move >= 0 ? "+" : ""}${tick(move)}  ${move >= 0 ? "+" : ""}${((move / p.p) * 100).toFixed(2)}%  ${n} bar${n === 1 ? "" : "s"}`, Math.min(q1[0], q1[2]) + 4, Math.min(q1[1], segs[2][1]) - 5);
      }
      if (d.kind === "plan") {
        const [, stop, goal] = segs, risk = Math.abs(d.pts[0].p - d.pts[1].p), gain = Math.abs(d.pts[2].p - d.pts[0].p);
        for (const [y, color] of [[goal[1], "rgba(47,191,113,.16)"], [stop[1], "rgba(239,83,80,.16)"]] as const) { g.fillStyle = color; g.fillRect(q1[0], Math.min(q1[1], y), q1[2] - q1[0], Math.abs(y - q1[1])); }
        g.fillStyle = "#e6e9ee";
        g.fillText(`${risk ? (gain / risk).toFixed(1) : "∞"} to 1`, q1[0] + 4, q1[1] - 4);
        g.fillText(`target ${d.pts[2].p}`, goal[0] + 4, goal[1] - 4); g.fillText(`stop ${d.pts[1].p}`, stop[0] + 4, stop[1] - 4);
      }
      if (d.kind === "ext") segs.forEach((q, i) => g.fillText(`${(EXT[i] * 100).toFixed(1)}%  ${tick(d.pts[2].p + (d.pts[1].p - d.pts[0].p) * EXT[i])}`, q[0] + 4, q[1] - 3));
      if (d.kind === "measure") g.fillStyle = up ? "#2fbf71" : "#ef5350";
      if (d.kind === "box" || d.kind === "measure") { const [[x1, y1], , [x2, y2]] = segs.map((q) => [q[0], q[1]]); g.globalAlpha = 0.08; g.fillRect(x1, y1, x2 - x1, y2 - y1); g.globalAlpha = 1; }
      if (d.kind === "fib") segs.forEach((q, i) => g.fillText(`${(FIB[i] * 100).toFixed(1)}%  ${(d.pts[1].p + (d.pts[0].p - d.pts[1].p) * FIB[i]).toFixed(2)}`, q[0] + 4, q[1] - 3));
    }
  }
}
