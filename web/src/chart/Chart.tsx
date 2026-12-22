import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AreaSeries, BarSeries, CandlestickSeries, ColorType, CrosshairMode, HistogramSeries, LineSeries, LineStyle, PriceScaleMode, TickMarkType, createChart,
  type IChartApi, type IPriceLine, type ISeriesApi, type SeriesType, type Time,
} from "lightweight-charts";
import { api, type Bar, type ChartData, type Library, type Order, type Position, type Quote, type Study } from "../api";
import type { Desk } from "../approval/Desk";
import { SYMBOL, px, short } from "../lib/format";
import { useStored, stored } from "../lib/stored";
import { askText } from "../lib/Ask";
import { saveFile } from "../lib/save";
import { NEEDS, Overlay, seconds, tick, type Drawing, type Point, type Tool } from "./overlay";
import { popOut } from "./Popout";
import Studies from "./Studies";

const TFS = ["1m", "5m", "15m", "30m", "1h", "4h", "D", "W", "M"];
const TYPES = { candles: "Candles", hollow: "Hollow candles", heikin: "Smoothed (Heikin Ashi)", bars: "Bars", line: "Line", area: "Area" } as const;
type Type = keyof typeof TYPES;
const TOOLS: [Tool, string, string][] = [["hline", "―", "Level"], ["vline", "│", "Vertical line"], ["trend", "⟋", "Trend line"], ["ray", "↗", "Ray: a trend line that keeps going"], ["arrow", "➔", "Arrow"], ["channel", "⫽", "Channel: two points, then the other side"], ["fork", "⋔", "Pitchfork: the start, then the high and the low"],
  ["fib", "≡", "Retracement: from the start of the move to its end"], ["ext", "≣", "Extension: a move's start and end, then where it pulled back to"], ["box", "▭", "Box"], ["measure", "⤢", "Measure"],
  ["plan", "⚖", "Risk and reward: entry, stop, target"], ["avwap", "Ⓥ", "Anchored VWAP: the bar to start from"], ["note", "✎", "Note"]];
const PALETTE = ["#e3b341", "#5b9dff", "#c678dd", "#56d4c2", "#ff8f6b", "#f5f5f5", "#9ccc65", "#f48fb1"];
const UP = "#2fbf71", DOWN = "#ef5350";
const SMA = (n: number): Study => ({ name: `SMA ${n}`, formula: `sma(close, ${n})`, pane: "price", style: [], levels: [] });
const START = [SMA(20), SMA(50), { ...SMA(0), name: "VWAP", formula: "vwap()" }];

interface Settings { symbol: string; tf: string; type: Type; log: boolean; ext: boolean; volume: boolean; profile: boolean; compare: string; studies: Study[] }
const intraday = (tf: string) => /[mh]$/.test(tf);
const NY = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", hourCycle: "h23", ...o });
const HM = NY({ hour: "2-digit", minute: "2-digit" }), MD = NY({ month: "short", day: "numeric" }), FULL = NY({ weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

function smooth(bars: Bar[]): Bar[] {
  let o = 0, c = 0;
  return bars.map((b, i) => {
    const close = (b.open + b.high + b.low + b.close) / 4, open = i ? (o + c) / 2 : (b.open + b.close) / 2;
    o = open; c = close;
    return { ...b, open, close, high: Math.max(b.high, open, close), low: Math.min(b.low, open, close) };
  });
}

/** One chart. Its symbol follows the page unless it is given its own. */
export default function Chart({ slot, small, page, quotes, orders, position, desk, lib, onLib, onAlert }: {
  slot: number; small: boolean; page: string; quotes: Record<string, Quote>; orders: Order[]; position?: Position; desk: Desk; lib: Library | null; onLib: () => void; onAlert: () => void;
}) {
  const [s, setS] = useStored<Settings>(`cs.chart.${slot}`, { symbol: "", tf: ["5m", "D", "1h", "W", "15m", "M"][slot] ?? "D", type: "candles", log: false, ext: false, volume: true, profile: false, compare: "", studies: START });
  const set = (x: Partial<Settings>) => setS((o) => ({ ...o, ...x }));
  const symbol = s.symbol || page, linked = symbol === page, quote = quotes[symbol];
  const [data, setData] = useState<ChartData & { key: string }>({ bars: [], studies: [], profile: null, key: "" });
  const [other, setOther] = useState<Bar[]>([]);
  const [err, setErr] = useState("");
  const [menu, setMenu] = useState<"" | "studies" | "view">("");
  const [tool, setTool] = useState<Tool | null>(null);
  const [pts, setPts] = useState<Point[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const [replay, setReplay] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const drawKey = `cs.draws.${symbol}.${intraday(s.tf) ? "i" : "d"}`;
  const [drawn, setDrawn] = useState<{ key: string; list: Drawing[] }>(() => ({ key: drawKey, list: stored(drawKey, []) }));
  const drawings = drawn.key === drawKey ? drawn.list : [];

  const root = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const main = useRef<ISeriesApi<SeriesType> | null>(null);
  const vol = useRef<ISeriesApi<"Histogram"> | null>(null);
  const rival = useRef<ISeriesApi<"Line"> | null>(null);
  const overlay = useRef(new Overlay());
  const plots = useRef<{ key: string; series: ISeriesApi<SeriesType>[][] }>({ key: "", series: [] });
  const orderLines = useRef<{ line: IPriceLine; order: Order }[]>([]);
  const avgLine = useRef<IPriceLine | null>(null);
  const drag = useRef<{ line: IPriceLine; order: Order } | null>(null);
  const fitted = useRef("");
  const past = useRef<Drawing[][]>([]);
  const moving = useRef<{ list: Drawing[]; id: string; from: [number, number]; at: ([number, number] | null)[]; only: number; now: Drawing[] } | null>(null);

  const save = useCallback((list: Drawing[], was = drawings) => { past.current.push(was); setDrawn({ key: drawKey, list }); localStorage.setItem(drawKey, JSON.stringify(list)); }, [drawKey, drawings]);
  useEffect(() => { setDrawn({ key: drawKey, list: stored(drawKey, []) }); setPicked(null); setPts([]); past.current = []; }, [drawKey]);

  // ---------------------------------------------------------- data
  const formulas = JSON.stringify(s.studies.map((x) => x.formula));
  const key = `${symbol}|${s.tf}|${s.ext}`;
  useEffect(() => { setReplay(null); setPlaying(false); }, [key]);
  useEffect(() => {
    let live = true;
    const load = () => api.chart({ symbol, tf: s.tf, ext: s.ext, studies: JSON.parse(formulas), profile: s.profile })
      .then((d) => { if (live) { setData({ ...d, key }); setErr(d.bars.length ? "" : `No ${s.tf} bars for ${symbol}`); } }).catch((e) => live && setErr(e.message));
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, intraday(s.tf) ? 10_000 : 60_000);
    return () => { live = false; clearInterval(t); };
  }, [symbol, s.tf, s.ext, s.profile, formulas, key]);
  useEffect(() => {
    if (!s.compare) { setOther([]); return; }
    let live = true;
    const load = () => api.chart({ symbol: s.compare, tf: s.tf, ext: s.ext, studies: [], profile: false }).then((d) => live && setOther(d.bars)).catch((e) => live && setErr(e.message));
    load();
    const t = setInterval(load, 30_000);
    return () => { live = false; clearInterval(t); };
  }, [s.compare, s.tf, s.ext]);

  const bars = useMemo(() => {
    const b = replay != null ? data.bars.slice(0, replay) : data.bars;
    return s.type === "heikin" ? smooth(b) : b;
  }, [data.bars, replay, s.type]);

  // ---------------------------------------------------------- the chart itself: rebuilt only when its type changes
  useEffect(() => {
    const c = createChart(box.current!, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "#0b0d10" }, textColor: "#9aa4b2", fontSize: 11, attributionLogo: true, panes: { separatorColor: "#1c2128", enableResize: true } },
      grid: { vertLines: { color: "#14181e" }, horzLines: { color: "#14181e" } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: "#1c2128" },
      localization: { timeFormatter: (t: Time) => (typeof t === "number" ? `${FULL.format(t * 1000)} ET` : String(t)) },
      timeScale: { borderColor: "#1c2128", timeVisible: true, secondsVisible: false, rightOffset: 6,
        tickMarkFormatter: (t: Time, kind: TickMarkType) => (typeof t !== "number" ? null : kind >= TickMarkType.Time ? HM.format(t * 1000) : MD.format(t * 1000)) },
    });
    const colors = { upColor: s.type === "hollow" ? "rgba(0,0,0,0)" : UP, downColor: DOWN, wickUpColor: UP, wickDownColor: DOWN };
    main.current = s.type === "line" ? c.addSeries(LineSeries, { color: "#5b9dff", lineWidth: 2 })
      : s.type === "area" ? c.addSeries(AreaSeries, { lineColor: "#5b9dff", topColor: "rgba(91,157,255,.35)", bottomColor: "rgba(91,157,255,0)", lineWidth: 2 })
      : s.type === "bars" ? c.addSeries(BarSeries, { upColor: UP, downColor: DOWN })
      : c.addSeries(CandlestickSeries, { ...colors, borderUpColor: UP, borderDownColor: DOWN, borderVisible: s.type === "hollow" });
    main.current.attachPrimitive(overlay.current);
    chart.current = c;
    return () => {
      c.remove();
      chart.current = main.current = vol.current = rival.current = avgLine.current = null;
      plots.current = { key: "", series: [] }; orderLines.current = []; fitted.current = "";
    };
  }, [s.type]);

  const shape = useCallback((b: Bar) => (s.type === "line" || s.type === "area" ? { time: b.time as Time, value: b.close } : { ...b, time: b.time as Time }), [s.type]);
  const volShape = (b: Bar) => ({ time: b.time as Time, value: b.volume, color: b.close >= b.open ? "rgba(47,191,113,.35)" : "rgba(239,83,80,.35)" });

  useEffect(() => {
    const c = chart.current, m = main.current;
    if (!c || !m || !data.key) return;
    m.setData(bars.map(shape) as never);
    overlay.current.set({ bars: data.bars.slice(0, bars.length) });
    if (s.volume && !vol.current) {
      vol.current = c.addSeries(HistogramSeries, { priceScaleId: "vol", priceFormat: { type: "volume" }, priceLineVisible: false, lastValueVisible: false });
      c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    }
    if (!s.volume && vol.current) { c.removeSeries(vol.current); vol.current = null; }
    vol.current?.setData(bars.map(volShape));
    if (other.length && !rival.current) rival.current = c.addSeries(LineSeries, { color: "#f5f5f5", lineWidth: 1, priceLineVisible: false });
    if (!other.length && rival.current) { c.removeSeries(rival.current); rival.current = null; }
    rival.current?.applyOptions({ title: s.compare });
    const from = bars.length ? seconds(bars[0].time) : 0, to = bars.length ? seconds(bars[bars.length - 1].time) : 0;
    rival.current?.setData(other.filter((b) => seconds(b.time) >= from && seconds(b.time) <= to).map((b) => ({ time: b.time as Time, value: b.close })));
    c.priceScale("right").applyOptions({ mode: other.length ? PriceScaleMode.Percentage : s.log ? PriceScaleMode.Logarithmic : PriceScaleMode.Normal });

    // Studies: rebuild the lines only when the set changes, else just refresh their data
    const want = JSON.stringify(s.studies);
    if (plots.current.key !== want && data.studies.length === s.studies.length) {
      plots.current.series.flat().forEach((x) => c.removeSeries(x));
      while (c.panes().length > 1) c.removePane(c.panes().length - 1);
      let pane = 0;
      plots.current = { key: want, series: s.studies.map((st, i) => {
        const at = st.pane === "own" && data.studies[i].plots.length ? ++pane : 0;
        const series = data.studies[i].plots.map((_, k) => {
          const color = PALETTE[(i + (st.pane === "own" ? k : 0)) % PALETTE.length], base = { priceLineVisible: false, lastValueVisible: st.pane === "own", crosshairMarkerVisible: false };
          return st.style[k] === "hist" ? c.addSeries(HistogramSeries, { ...base, color: "rgba(91,157,255,.5)" }, at)
            : c.addSeries(LineSeries, { ...base, color, lineWidth: 1, ...(st.style[k] === "dots" ? { lineVisible: false, pointMarkersVisible: true, pointMarkersRadius: 1.5 } : {}) }, at);
        });
        st.levels.forEach((price) => series[0]?.createPriceLine({ price, color: "#3a4150", lineStyle: LineStyle.Dashed, axisLabelVisible: false, lineWidth: 1 }));
        if (at) c.panes()[at]?.setStretchFactor(0.25);
        return series;
      }) };
    }
    if (plots.current.key === want) {
      plots.current.series.forEach((set_, i) => set_.forEach((x, k) => {
        const hist = s.studies[i].style[k] === "hist", vals = data.studies[i]?.plots[k] ?? [];
        x.setData(bars.map((b, j) => {
          const value = vals[j];
          if (value == null) return { time: b.time as Time };
          return { time: b.time as Time, value, ...(hist && value < 0 ? { color: "rgba(239,83,80,.5)" } : {}) };
        }) as never);
      }));
    }
    if (fitted.current !== data.key && bars.length) {
      fitted.current = data.key;
      const n = bars.length;
      c.timeScale().setVisibleLogicalRange({ from: Math.max(0, n - 160), to: n + 6 });
    }
  }, [bars, data, other, s.volume, s.log, s.studies, s.type, s.compare, shape]);

  // The live price moves the last bar between reloads
  useEffect(() => {
    const last = data.bars[data.bars.length - 1];
    if (!last || !quote?.last || replay != null || data.key !== key || s.type === "heikin") return;
    const b = { ...last, close: quote.last, high: Math.max(last.high, quote.last), low: Math.min(last.low, quote.last) };
    main.current?.update(shape(b) as never);
  }, [quote?.last, data, replay, key, s.type, shape]);

  // ---------------------------------------------------------- orders, cost and drawings
  const mine = linked ? orders : [];
  useEffect(() => {
    const m = main.current;
    if (!m || drag.current) return;
    orderLines.current.forEach(({ line }) => m.removePriceLine(line));
    if (avgLine.current) m.removePriceLine(avgLine.current);
    avgLine.current = null; orderLines.current = [];
    for (const o of mine) {
      const price = o.stop ?? o.limit;
      if (price == null) continue;
      const buy = o.side === "buy" || o.side === "buy_to_cover";
      orderLines.current.push({ order: o, line: m.createPriceLine({ price, color: buy ? UP : DOWN, lineWidth: 2, lineStyle: o.status === "pending" ? LineStyle.Dotted : LineStyle.Solid,
        title: `${o.side.replace(/_/g, " ")} ${o.qty} ${o.stop ? "stp" : "lmt"}${o.cancelable ? " ⇕" : ""}`, axisLabelVisible: true }) });
    }
    if (linked && position?.avg) avgLine.current = m.createPriceLine({ price: position.avg, color: "#5b9dff", lineStyle: LineStyle.Dashed, lineWidth: 1, title: `avg ${position.qty}`, axisLabelVisible: true });
  }, [JSON.stringify(mine), position?.avg, position?.qty, linked, s.type]); // eslint-disable-line
  useEffect(() => { overlay.current.set({ drawings, picked, profile: s.profile ? data.profile : null }); }, [drawings, picked, s.profile, data.profile, s.type]);

  const drop = useCallback(() => { if (picked) { save(drawings.filter((d) => d.id !== picked)); setPicked(null); } }, [picked, drawings, save]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (e.key === "Escape") { setTool(null); setPts([]); setPicked(null); setMenu(""); }
      if (e.key.toLowerCase() === "z" && (e.metaKey || e.ctrlKey) && !e.shiftKey && past.current.length && root.current?.matches(":hover") && !/INPUT|TEXTAREA/.test((e.target as HTMLElement).tagName)) {
        e.preventDefault();
        save(past.current.pop()!); past.current.pop(); setPicked(null);       // undoing isn't itself undoable
      }
      if ((e.key === "Delete" || e.key === "Backspace") && picked && !/INPUT|TEXTAREA|SELECT/.test((e.target as HTMLElement).tagName)) drop();
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [picked, drop, save]);

  useEffect(() => {
    const el = box.current!;
    let from = { x: 0, y: 0 };
    const press = (e: MouseEvent) => { from = { x: e.clientX, y: e.clientY }; };
    // Read from the page: the chart's own click event drops a second click that comes quickly after the first
    const click = async (e: MouseEvent) => {
      const c = chart.current, m = main.current, r = el.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
      if (!c || !m || Math.hypot(e.clientX - from.x, e.clientY - from.y) > 4 || x > c.timeScale().width() || y > c.panes()[0].getHeight()) return;
      if (!tool) { setPicked(overlay.current.hit(x, y, c.timeScale().width(), c.panes()[0].getHeight())); return; }
      const at = overlay.current.point(x, y);
      if (!at) return;
      const next = [...pts, at];
      if (next.length < NEEDS[tool]) { setPts(next); return; }
      setPts([]); setTool(null);
      const text = tool === "note" ? await askText("Note") ?? "" : undefined;
      if (tool !== "note" || text) save([...drawings, { id: Math.random().toString(36).slice(2), kind: tool, pts: next, text }]);
    };
    el.addEventListener("mousedown", press, true);
    el.addEventListener("click", click);
    return () => { el.removeEventListener("mousedown", press, true); el.removeEventListener("click", click); };
  }, [tool, pts, drawings, save]);

  // Drag an order line to move the order: the move becomes a ticket to approve
  useEffect(() => {
    const el = box.current!;
    const near = (y: number) => orderLines.current.find(({ line, order }) => {
      const at = main.current?.priceToCoordinate(line.options().price);
      return order.cancelable && at != null && Math.abs(at - y) < 6;
    });
    const yOf = (e: MouseEvent) => e.clientY - el.getBoundingClientRect().top;
    // Drag a drawing: a corner moves that point, anywhere else moves the whole thing
    const grab = (e: MouseEvent) => {
      const c = chart.current, x = e.clientX - el.getBoundingClientRect().left, y = yOf(e), o = overlay.current;
      if (!c || x > c.timeScale().width() || y > c.panes()[0].getHeight()) return;
      const id = o.hit(x, y, c.timeScale().width(), c.panes()[0].getHeight()), d = drawings.find((v) => v.id === id);
      if (!d) return;
      const at = d.pts.map((p) => o.xy(p));
      moving.current = { list: drawings, now: drawings, id: d.id, from: [x, y], at, only: at.findIndex((p) => p && Math.hypot(p[0] - x, p[1] - y) < 9) };
      c.applyOptions({ handleScroll: false, handleScale: false });
      e.preventDefault(); e.stopPropagation();
    };
    const down = (e: MouseEvent) => {
      if (tool) return;
      const hit = near(yOf(e));
      if (!hit) { grab(e); return; }
      drag.current = hit;
      chart.current?.applyOptions({ handleScroll: false, handleScale: false });
      e.preventDefault(); e.stopPropagation();
    };
    const move = (e: MouseEvent) => {
      const g = moving.current;
      if (g) {
        const dx = e.clientX - el.getBoundingClientRect().left - g.from[0], dy = yOf(e) - g.from[1];
        g.now = g.list.map((d) => d.id !== g.id ? d : { ...d, pts: d.pts.map((p, i) => { const q = g.at[i]; if (!q || (g.only >= 0 && i !== g.only)) return p; const to = overlay.current.point(q[0] + dx, q[1] + dy); return to ? { t: Math.abs(dx) < 2 ? p.t : to.t, p: Math.abs(dy) < 1 ? p.p : to.p } : p; }) });
        overlay.current.set({ drawings: g.now });
        return;
      }
      if (drag.current) {
        const p = main.current?.coordinateToPrice(yOf(e));
        if (p != null) drag.current.line.applyOptions({ price: tick(p) });
        return;
      }
      el.style.cursor = near(yOf(e)) ? "ns-resize" : tool ? "crosshair" : "";
    };
    const up = () => {
      const g = moving.current;
      if (g) {
        moving.current = null;
        chart.current?.applyOptions({ handleScroll: true, handleScale: true });
        if (JSON.stringify(g.now) !== JSON.stringify(g.list)) { save(g.now, g.list); setPicked(g.id); }
        return;
      }
      const d = drag.current;
      if (!d) return;
      drag.current = null;
      chart.current?.applyOptions({ handleScroll: true, handleScale: true });
      const to = d.line.options().price, was = d.order.stop ?? d.order.limit;
      if (was == null) return;
      d.line.applyOptions({ price: was });            // the line shows what is working until the change is sent
      if (to !== was) desk.propose(() => api.change(d.order.account, d.order.id, to, null));
    };
    el.addEventListener("mousedown", down, true);
    el.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    return () => { el.removeEventListener("mousedown", down, true); el.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
  }, [tool, desk, drawings, save]);

  useEffect(() => {
    if (!playing) return;
    const t = setInterval(() => setReplay((r) => {
      if (r == null || r >= data.bars.length) { setPlaying(false); return r; }
      return r + 1;
    }), 400);
    return () => clearInterval(t);
  }, [playing, data.bars.length]);

  const pick = (raw: string) => {
    const v = raw.trim().toUpperCase();
    if (!v) set({ symbol: "" });
    else if (v.startsWith("=") || SYMBOL.test(v)) set({ symbol: v === page ? "" : v });
  };
  const setTf = (v: string) => { const t = /^\d+$/.test(v) ? `${v}m` : v.length === 1 ? v.toUpperCase() : v.toLowerCase(); if (/^([1-9]\d{0,2}m|[1-6]h|[DWMQY])$/.test(t)) set({ tf: t }); };
  const sel = drawings.find((d) => d.id === picked);
  const watch = async () => {
    if (!sel) return;
    try {
      await (sel.kind === "hline" ? api.addAlert({ symbol, kind: "price", op: "cross", value: sel.pts[0].p })
        : api.addAlert({ symbol, kind: "line", op: "cross", tf: s.tf, line: sel.pts.slice(0, 2).map((p) => [p.t, p.p]) }));
      onAlert(); setPicked(null);
    } catch (e) { setErr((e as Error).message); }
  };
  const at = bars.length - 1;

  return (
    <div className="chart" ref={root}>
      <div className="chart-bar">
        <form onSubmit={(e) => { e.preventDefault(); const f = e.currentTarget; pick((new FormData(f).get("s") as string) ?? ""); f.reset(); }}>
          <input name="s" className="slot-sym" aria-label="This chart's symbol" placeholder={symbol} title="Type a symbol to give this chart its own, or a combination like =SPY/QQQ. Empty follows the page." />
        </form>
        {s.symbol ? <button type="button" className="chip" title="Follow the page's symbol again" onClick={() => set({ symbol: "" })}>follow {page}</button> : null}
        {small ? <select aria-label="Interval" value={s.tf} onChange={(e) => set({ tf: e.target.value })}>{[...new Set([...TFS, s.tf])].map((t) => <option key={t}>{t}</option>)}</select> : <div className="seg">
          {[...new Set([...TFS, s.tf])].map((t) => <button key={t} type="button" className={t === s.tf ? "on" : ""} onClick={() => set({ tf: t })}>{t}</button>)}
          <button type="button" title="Any interval: 7m, 45m, 2h, Q, Y" onClick={async () => { const v = await askText("Interval: 1m to 390m, 1h to 6h, D W M Q Y", s.tf); if (v) setTf(v.trim()); }}>…</button>
        </div>}
        <button type="button" className={`chip ${menu === "studies" ? "on" : ""}`} onClick={() => setMenu(menu === "studies" ? "" : "studies")}>{small ? "ƒ" : "ƒ Studies"}</button>
        <button type="button" className={`chip ${menu === "view" ? "on" : ""}`} onClick={() => setMenu(menu === "view" ? "" : "view")}>View</button>
        {small ? <select aria-label="Draw" value={tool ?? ""} onChange={(e) => { setPts([]); setPicked(null); setTool((e.target.value || null) as Tool | null); }}><option value="">Draw</option>{TOOLS.map(([t, , name]) => <option key={t} value={t}>{name.split(":")[0]}</option>)}</select>
          : <div className="seg">{TOOLS.map(([t, icon, name]) => <button key={t} type="button" aria-label={name} title={name} className={tool === t ? "on" : ""} onClick={() => { setPts([]); setPicked(null); setTool(tool === t ? null : t); }}>{icon}</button>)}</div>}
        {replay == null ? <button type="button" className="chip" title="Replay from earlier in the history" disabled={data.bars.length < 20} onClick={() => setReplay(Math.floor(data.bars.length * 0.6))}>{small ? "⏮" : "⏮ Replay"}</button> : (
          <div className="seg">
            <button type="button" aria-label="Back one bar" onClick={() => setReplay((r) => Math.max(10, (r ?? 0) - 1))}>◀</button>
            <button type="button" aria-label={playing ? "Pause" : "Play"} onClick={() => setPlaying((x) => !x)}>{playing ? "❚❚" : "▶"}</button>
            <button type="button" aria-label="Forward one bar" onClick={() => setReplay((r) => Math.min(data.bars.length, (r ?? 0) + 1))}>▶|</button>
            <button type="button" onClick={() => { setReplay(null); setPlaying(false); }}>Exit {replay}/{data.bars.length}</button>
          </div>
        )}
        {!small ? <>
          <button type="button" className="chip" title="Save this chart as a picture" onClick={() => { const c = chart.current?.takeScreenshot(true); if (c) saveFile(`${symbol.replace(/[^A-Z0-9.]/g, "_")}-${s.tf}.png`, c.toDataURL("image/png")); }}>Save image</button>
          {slot < 9 ? <button type="button" className="chip" title="Open this chart in its own window" onClick={() => popOut(symbol)}>Pop out</button> : null}
        </> : null}
      </div>
      <div className="chart-box">
        <div className="chart-canvas" ref={box} />
        <div className="legend">
          {symbol !== page ? <b>{symbol}</b> : null}
          {s.studies.map((st, i) => (
            <span key={st.name} title={st.formula}>
              <i style={{ background: PALETTE[i % PALETTE.length] }} />{st.name}{" "}
              {data.studies[i]?.error ? <em className="bad">{data.studies[i].error}</em> : <b>{(data.studies[i]?.plots ?? []).map((p) => short(p[at])).join(" ")}</b>}
              <button type="button" className="x" aria-label={`Remove ${st.name}`} onClick={() => set({ studies: s.studies.filter((x) => x.name !== st.name) })}>×</button>
            </span>
          ))}
        </div>
        {err ? <div className="chart-err">{err}</div> : null}
        {tool ? <div className="chart-hint">{TOOLS.find((t) => t[0] === tool)![2].split(":")[0]}: click point {pts.length + 1} of {NEEDS[tool]} · Esc to stop</div> : null}
        {sel ? <div className="chart-hint row gap">{["hline", "trend", "ray"].includes(sel.kind) && !symbol.startsWith("=") ? <button type="button" className="link" onClick={watch}>Alert me when price crosses it</button> : null}<button type="button" className="link" onClick={drop}>Delete</button>{PALETTE.slice(0, 6).map((color) => <button key={color} type="button" className="swatch" style={{ background: color }} aria-label={`Color ${color}`} onClick={() => save(drawings.map((d) => (d.id === picked ? { ...d, color } : d)))} />)}</div> : null}
        {replay != null ? <div className="chart-hint replay">Replay · last bar {px(bars[at]?.close)}</div> : null}
        {menu === "studies" && lib ? <Studies on={s.studies} onChange={(studies) => set({ studies })} lib={lib} onLib={onLib} onClose={() => setMenu("")} /> : null}
        {menu === "view" ? (
          <div className="pop" role="dialog" aria-label="View">
            <label>Draw as<select value={s.type} onChange={(e) => set({ type: e.target.value as Type })}>{Object.entries(TYPES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
            {([["volume", "Volume"], ["profile", "Volume by price (estimate from bars)"], ["log", "Log scale"], ["ext", "Extended hours"]] as const).map(([k, v]) => <label key={k} className="check"><input type="checkbox" checked={s[k]} onChange={(e) => set({ [k]: e.target.checked })} />{v}</label>)}
            <label>Compare, in percent<input defaultValue={s.compare} placeholder="QQQ" onKeyDown={(e) => { if (e.key === "Enter") e.currentTarget.blur(); }} onBlur={(e) => { const v = e.target.value.trim().toUpperCase(); if (!v || SYMBOL.test(v)) set({ compare: v }); }} /></label>
            <button type="button" className="btn" disabled={!drawings.length} onClick={() => save([])}>Clear {drawings.length} drawing{drawings.length === 1 ? "" : "s"}</button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
