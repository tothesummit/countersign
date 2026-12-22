import { useState } from "react";
import { api, type ScanBody, type ScanResult } from "../api";
import { clock, pct, px, short, tone } from "../lib/format";
import { useStored } from "../lib/stored";

type Form = { minPrice: string; maxPrice: string; minChange: string; maxChange: string; volume: string; sort: ScanBody["sort"] };
const START: Form = { minPrice: "5", maxPrice: "", minChange: "3", maxChange: "", volume: "500000", sort: "up" };
const PRESETS: [string, Form][] = [
  ["Gainers", START],
  ["Losers", { ...START, minChange: "", maxChange: "-3", sort: "down" }],
  ["Most active", { ...START, minChange: "", sort: "volume" }],
];
const VOLUMES: [string, string][] = [["", "any"], ["100000", "100K"], ["500000", "500K"], ["1000000", "1M"], ["5000000", "5M"], ["20000000", "20M"]];
const n = (s: string) => { const v = parseFloat(s.replace(/[$,%\s]/g, "")); return Number.isFinite(v) ? v : null; };

/** The market by price, change and volume. It finds symbols to look at; clicking one only opens its chart. */
export default function Scan({ symbol, onPick, onSave }: { symbol: string; onPick: (s: string) => void; onSave: (symbols: string[]) => void }) {
  const [form, setForm] = useStored<Form>("cs.scan", START);
  const [out, setOut] = useState<ScanResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [saved, setSaved] = useState(false);

  const run = async (f: Form) => {
    setForm(f); setBusy(true); setErr(""); setSaved(false);
    try {
      setOut(await api.scan({ min_price: n(f.minPrice), max_price: n(f.maxPrice), min_change: n(f.minChange), max_change: n(f.maxChange), min_volume: n(f.volume), sort: f.sort }));
    } catch (e) { setOut(null); setErr((e as Error).message); }
    setBusy(false);
  };
  const box = (k: "minPrice" | "maxPrice" | "minChange" | "maxChange", label: string) => (
    <label>{label}<input inputMode="decimal" placeholder="any" value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>
  );
  return (
    <div className="scan">
      <div className="row gap">{PRESETS.map(([name, f]) => <button key={name} type="button" className="chip" disabled={busy} onClick={() => run(f)}>{name}</button>)}</div>
      <form onSubmit={(e) => { e.preventDefault(); if (!busy) run(form); }}>
        <div className="grid2">
          {box("minPrice", "Price from")}{box("maxPrice", "Price to")}
          {box("minChange", "Day % from")}{box("maxChange", "Day % to")}
          <label>Volume at least<select value={form.volume} onChange={(e) => setForm({ ...form, volume: e.target.value })}>{VOLUMES.map(([v, t]) => <option key={v} value={v}>{t}</option>)}</select></label>
          <label>Show first<select value={form.sort} onChange={(e) => setForm({ ...form, sort: e.target.value as Form["sort"] })}><option value="up">biggest gain</option><option value="down">biggest drop</option><option value="volume">most volume</option></select></label>
        </div>
        <button className="btn full" disabled={busy}>{busy ? "Scanning…" : "Scan the market"}</button>
      </form>
      {err ? <div className="bad small">{err}</div> : null}
      {out ? <>
        <p className="muted small">{out.matched.toLocaleString("en-US")} of {out.scanned.toLocaleString("en-US")} match{out.matched > out.rows.length ? `, first ${out.rows.length} shown` : ""} · fetched {clock(out.at)}. {out.note}</p>
        {out.rows.length ? <>
          <table className="wl">
            <thead><tr><th>Symbol</th><th>Last</th><th>Day %</th><th>Volume</th></tr></thead>
            <tbody>{out.rows.map((r) => (
              <tr key={r.symbol} title={r.name} className={r.symbol === symbol ? "sel" : ""} onClick={() => onPick(r.symbol)}>
                <td className="sym">{r.symbol}</td><td className="num">{px(r.last)}</td><td className={`num ${tone(r.change_pct)}`}>{pct(r.change_pct)}</td><td className="num">{short(r.volume)}</td>
              </tr>))}</tbody>
          </table>
          <button type="button" className="chip" disabled={saved} onClick={() => { onSave(out.rows.map((r) => r.symbol)); setSaved(true); }}>{saved ? "Saved: pick Scan results in a list" : "Save as a list"}</button>
        </> : <p className="muted small">Nothing matches. Before the open, volume is close to zero, so set it to any.</p>}
      </> : null}
    </div>
  );
}
