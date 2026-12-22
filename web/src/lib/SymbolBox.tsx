import { useEffect, useState } from "react";
import { api, type Listing } from "../api";
import { SYMBOL } from "./format";

/** Type a ticker, or a company's name and pick from the list. */
export default function SymbolBox({ symbol, onPick }: { symbol: string; onPick: (s: string) => void }) {
  const [v, setV] = useState("");
  const [hits, setHits] = useState<{ q: string; rows: Listing[] }>({ q: "", rows: [] });
  const [at, setAt] = useState(-1);
  const q = v.trim();
  useEffect(() => {
    setAt(-1);
    if (!q) return;
    let live = true;
    const t = setTimeout(() => api.search(q).then((rows) => live && setHits({ q, rows })).catch(() => undefined), 180);
    return () => { live = false; clearTimeout(t); };
  }, [q]);
  const rows = q && hits.q ? hits.rows : [];
  const pick = (s: string) => { onPick(s); setV(""); };
  const enter = () => {
    const t = q.toUpperCase();
    const isName = hits.q === q && rows.length > 0 && !rows.some((r) => r.symbol.startsWith(t));
    if (at < 0 && isName && rows.length > 1) { setAt(0); return; }        // "apple" fits several companies: show which one, then Enter again
    const s = at >= 0 ? rows[at].symbol : isName ? rows[0].symbol : t;
    if (SYMBOL.test(s)) pick(s);
  };
  return (
    <form className="symbox" onSubmit={(e) => { e.preventDefault(); enter(); }}>
      <input className="sym-input" value={v} placeholder={symbol} aria-label="Symbol or company" autoComplete="off" spellCheck={false}
        onChange={(e) => setV(e.target.value)} onBlur={() => setTimeout(() => setV(""), 150)}
        onKeyDown={(e) => {
          if (e.key === "Escape") setV("");
          if ((e.key === "ArrowDown" || e.key === "ArrowUp") && rows.length) { e.preventDefault(); setAt((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + rows.length) % rows.length); }
        }} />
      {rows.length ? <ul className="hits" role="listbox">{rows.map((r, i) => <li key={r.symbol} role="option" aria-selected={i === at} className={i === at ? "on" : ""} onMouseDown={(e) => { e.preventDefault(); pick(r.symbol); }}><b>{r.symbol}</b><span>{r.name}</span></li>)}</ul> : null}
    </form>
  );
}
