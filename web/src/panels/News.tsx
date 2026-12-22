import { useEffect, useState } from "react";
import { api, type Headline } from "../api";

const ago = (t?: number | null) => { if (!t) return ""; const m = Math.max(0, Date.now() / 1000 - t) / 60; return m < 60 ? `${Math.round(m)}m` : m < 1440 ? `${Math.round(m / 60)}h` : `${Math.round(m / 1440)}d`; };

/** Headlines to read. Nothing here fills a ticket or reaches the model. */
export default function News({ symbol, supported, broker }: { symbol: string; supported: boolean; broker: string }) {
  const [rows, setRows] = useState<Headline[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!supported) return;
    let live = true;
    setRows(null); setErr("");
    const load = () => api.news(symbol).then((r) => { if (live) { setRows(r); setErr(""); } }).catch((e) => live && setErr(e.message));
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [symbol, supported]);
  if (!supported) return <p className="muted small">{broker} doesn't supply news through its API. Alpaca does.</p>;
  return (
    <div>
      <div className="muted small">{symbol} headlines. Read only: news can never become an order.</div>
      {err ? <div className="bad small">{err}</div> : null}
      <ul className="jlist news">
        {rows?.map((n, i) => <li key={i}><span className="mono muted">{ago(n.at)}</span><span className="grow">{n.url ? <a href={n.url} target="_blank" rel="noreferrer noopener">{n.text}</a> : n.text}<i>{n.source}</i></span></li>)}
        {rows && !rows.length ? <li className="muted small">No recent headlines.</li> : null}
      </ul>
    </div>
  );
}
