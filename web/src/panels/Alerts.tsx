import { useCallback, useEffect, useState } from "react";
import { api, type AlertKind, type AlertRow, type Library, type Quote } from "../api";
import { askText } from "../lib/Ask";
import Formula from "../lib/Formula";
import { clock, num, px } from "../lib/format";

const KINDS: Record<Exclude<AlertKind, "line">, string> = { price: "Price", move: "Move on the day, %", vwap: "Today's VWAP", formula: "A formula" };
const level = (r: AlertRow) => (r.kind === "price" ? px(r.value) : r.kind === "move" ? `${(r.value ?? 0) > 0 ? "+" : ""}${r.value}% on the day` : r.kind === "vwap" ? "VWAP" : r.kind === "line" ? `your ${r.tf} line` : "");

/** Alerts, checked by the local process with every page closed. Draw a line on the chart to alert on it. */
export default function Alerts({ symbol, quote, version, lib }: { symbol: string; quote?: Quote; version: number; lib: Library | null }) {
  const [rows, setRows] = useState<AlertRow[]>([]);
  const [kind, setKind] = useState<Exclude<AlertKind, "line">>("price");
  const [op, setOp] = useState("cross");
  const [value, setValue] = useState("");
  const [formula, setFormula] = useState("");
  const [tf, setTf] = useState("5m");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const load = useCallback(() => api.alerts().then(setRows).catch(() => undefined), []);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load, version]);

  const add = async () => {
    setErr("");
    const v = kind === "move" ? parseFloat(value) : num(value);
    try { await api.addAlert({ symbol, kind, op, tf, formula, value: kind === "price" || kind === "move" ? v : null, note }); setValue(""); setNote(""); load(); }
    catch (e) { setErr((e as Error).message); }
  };
  const again = async (r: AlertRow) => {
    const typed = r.kind === "price" || r.kind === "move" ? await askText("Watch again at", String(r.value)) : "";
    if (typed != null) api.rearm(r.id, typed ? parseFloat(typed) : undefined).then(load);
  };
  const ready = kind === "price" ? !!num(value) : kind === "move" ? !!parseFloat(value) : kind === "formula" ? !!formula.trim() : true;
  return (
    <div className="alerts">
      <div className="grid2">
        <label>Alert on {symbol}<select value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        {kind === "formula" ? <label>On bars of<select value={tf} onChange={(e) => setTf(e.target.value)}>{["1m", "5m", "15m", "30m", "1h", "D", "W"].map((t) => <option key={t}>{t}</option>)}</select></label>
          : <label>When it<select value={op} onChange={(e) => setOp(e.target.value)}><option value="cross">crosses</option><option value="above">rises above</option><option value="below">drops below</option></select></label>}
        {kind === "price" || kind === "move" ? <label>{kind === "price" ? "Price" : "Percent"}<input inputMode="decimal" value={value} placeholder={kind === "price" ? px(quote?.last) : "-3"} onChange={(e) => setValue(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && ready) add(); }} /></label> : null}
        <label>Note<input value={note} onChange={(e) => setNote(e.target.value)} /></label>
      </div>
      {kind === "formula" ? <><Formula lib={lib} value={formula} onChange={setFormula} placeholder="crosses_above(close, vwap())" /><p className="muted small">Fires when it turns true. If it is true already, it waits for it to turn false first.</p></> : null}
      <button type="button" className="btn full" disabled={!ready} onClick={add}>Set alert</button>
      {err ? <div className="bad small">{err}</div> : null}
      <ul className="alist">
        {rows.map((r) => (
          <li key={r.id} className={r.fired_at ? "fired" : ""}>
            <span className="sym">{r.symbol}</span>
            <span>{r.kind === "formula" ? <code title={r.formula}>{r.tf}: {r.formula.split("\n").pop()}</code> : <>{r.op === "cross" ? "crosses" : r.op} {level(r)}</>}</span>
            <span className={`small grow ${r.error ? "bad" : "muted"}`}>{r.error ?? (r.fired_at ? `fired ${clock(r.fired_at)} at ${px(r.fired_price)}` : r.last_relation ? `now ${r.last_relation}` : "arming")}{r.note ? ` · ${r.note}` : ""}</span>
            {r.fired_at ? <button type="button" className="link small" onClick={() => again(r)}>again</button> : null}
            <button type="button" className="x" aria-label="Remove alert" onClick={() => api.delAlert(r.id).then(load)}>×</button>
          </li>
        ))}
        {!rows.length ? <li className="muted small">No alerts.</li> : null}
      </ul>
    </div>
  );
}
