import { useState } from "react";
import type { EarningsCalendar, Report } from "../api";
import { useStored } from "../lib/stored";

const day = (d: string) => new Date(d + "T12:00:00");
export const reportDay = (d: string) => day(d).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
/** Projected dates run early or late, so they warn sooner. */
export const reportSoon = (r: Report) => (day(r.date).getTime() - Date.now()) / 86_400_000 < (r.when ? 7 : 14);
const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
/** The Monday `n` weeks from this one. On a weekend, this week is the one about to start. */
const monday = (n: number) => { const d = new Date(), w = d.getDay(); d.setDate(d.getDate() + (w === 6 ? 2 : 1 - w) + n * 7); return iso(d); };

/** When companies are expected to report. Clicking one only opens its chart. */
export default function Earnings({ cal, err, mine, symbol, onPick, onKeys }: {
  cal: EarningsCalendar | null; err: string; mine: string[]; symbol: string; onPick: (s: string) => void; onKeys: () => void;
}) {
  const [all, setAll] = useStored("cs.earnings.all", false);
  const [week, setWeek] = useState(0);
  if (err) return <p className="bad small">{err}</p>;
  if (!cal) return <p className="muted small">Loading…</p>;
  if (cal.needs_key) return (
    <div className="earnings">
      <p className="small">Your broker doesn't supply earnings dates. They come from Alpha Vantage, which gives out free keys at alphavantage.co/support.</p>
      <p className="muted small">Countersign downloads the whole calendar once a day, so Alpha Vantage never sees which symbols you follow.</p>
      <button type="button" className="btn" onClick={onKeys}>Add a key</button>
    </div>
  );
  const own = new Set(mine);
  const rows = all ? cal.rows.filter((r) => r.date >= monday(week) && r.date < monday(week + 1)) : cal.rows.filter((r) => own.has(r.symbol));
  const listed = new Set(cal.rows.map((r) => r.symbol));
  const missing = mine.filter((s) => !listed.has(s));
  const days = rows.reduce<Record<string, Report[]>>((o, r) => { (o[r.date] ??= []).push(r); return o; }, {});
  const last = cal.rows.at(-1)?.date ?? "";
  return (
    <div className="earnings">
      <div className="seg tiny" role="group" aria-label="Companies shown">
        <button type="button" className={all ? "" : "on"} onClick={() => setAll(false)}>My symbols</button><button type="button" className={all ? "on" : ""} onClick={() => setAll(true)}>All companies</button>
      </div>
      {all ? <div className="row gap">
        <button type="button" className="chip" disabled={!week} onClick={() => setWeek(week - 1)} aria-label="Earlier week">‹</button>
        <span className="grow small">Week of {reportDay(monday(week)).replace(/^\w+, /, "")} · {rows.length}</span>
        <button type="button" className="chip" disabled={monday(week + 1) > last} onClick={() => setWeek(week + 1)} aria-label="Later week">›</button>
      </div> : null}
      {cal.error ? <div className="bad small">{cal.error}. Showing the calendar from {new Date(cal.at! * 1000).toLocaleDateString("en-US")}.</div> : null}
      {rows.length ? <table className="wl"><colgroup><col /><col style={{ width: 76 }} /><col style={{ width: 48 }} /></colgroup><tbody>{Object.entries(days).map(([d, list]) => [
        <tr key={d} className="day"><td colSpan={3}>{reportDay(d)}</td></tr>,
        ...list.map((r) => (
          <tr key={r.symbol + d} title={r.name} className={r.symbol === symbol ? "sel" : ""} onClick={() => onPick(r.symbol)}>
            <td><span className="sym">{r.symbol}</span> <span className="muted small">{r.name}</span></td><td className={`small ${r.when ? "" : "muted"}`}>{r.when || "projected"}</td><td className="num" title="Expected earnings per share">{r.estimate == null ? "—" : r.estimate.toFixed(2)}</td>
          </tr>)),
      ])}</tbody></table> : <p className="muted small">{all ? "Nobody is listed for this week." : "None of your symbols is listed in the next three months."}</p>}
      {!all && missing.length ? <p className="muted small">No date listed for {missing.slice(0, 12).join(", ")}{missing.length > 12 ? ` and ${missing.length - 12} more` : ""}. Funds don't report, but this source misses some companies too.</p> : null}
      <p className="muted small">{rows.length ? "The number is expected earnings per share. " : ""}{cal.note}</p>
    </div>
  );
}
