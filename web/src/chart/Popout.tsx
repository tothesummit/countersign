import { useCallback, useEffect, useState } from "react";
import { api, type Library, type Quote } from "../api";
import type { Desk } from "../approval/Desk";
import { pct, px, tone } from "../lib/format";
import Chart from "./Chart";

const none = () => undefined;
const DESK: Desk = { pending: null, left: 0, busy: false, note: null, propose: none, ask: none, tell: none, go: none, clear: none };

declare global { interface Window { pywebview?: { api?: { popout: (symbol: string) => void } } } }
export const popOut = (symbol: string) => (window.pywebview?.api ? window.pywebview.api.popout(symbol) : window.open(`/?chart=${encodeURIComponent(symbol)}`, "_blank", "popup,width=900,height=640"));

/** One chart in a window of its own, for a second monitor. It shows no orders and can't make one. */
export default function Popout({ start }: { start: string }) {
  const [symbol, setSymbol] = useState(start);
  const [follow, setFollow] = useState(false);
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const [lib, setLib] = useState<Library | null>(null);
  const loadLib = useCallback(() => { api.library().then(setLib).catch(none); }, []);
  useEffect(loadLib, [loadLib]);
  useEffect(() => { document.title = `${symbol} · Countersign`; }, [symbol]);
  useEffect(() => {
    if (!follow) return;
    const read = () => { try { const s = JSON.parse(localStorage.getItem("cs.symbol") ?? ""); if (s) setSymbol(s); } catch { /* nothing chosen yet */ } };
    read();
    window.addEventListener("storage", read);
    return () => window.removeEventListener("storage", read);
  }, [follow]);
  useEffect(() => {
    if (symbol.startsWith("=")) return;
    const es = new EventSource(`/api/stream?symbols=${encodeURIComponent(symbol)}`);
    es.onmessage = (m) => { const q = JSON.parse(m.data).q?.[symbol]; if (q) setQuotes((o) => ({ [symbol]: { ...(o[symbol] ?? { symbol }), ...q } })); };
    return () => es.close();
  }, [symbol]);
  const q = quotes[symbol];
  return (
    <div className="popout">
      <div className="quote-bar"><b>{symbol}</b><span className="big">{px(q?.last)}</span><span className={tone(q?.change_pct)}>{pct(q?.change_pct)}</span><span className="grow" />
        <label className="check"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />Follow the main window</label></div>
      <Chart slot={9} small={false} page={symbol} quotes={quotes} orders={[]} desk={DESK} lib={lib} onLib={loadLib} onAlert={none} />
    </div>
  );
}
