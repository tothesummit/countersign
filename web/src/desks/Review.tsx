import { useCallback, useEffect, useState } from "react";
import { api, type Account, type Review as Data, type Trip } from "../api";
import { pct, pnl, px, tone, usd } from "../lib/format";
import { nameOf } from "../lib/options";
import { saveCsv } from "../lib/save";
import { useStored } from "../lib/stored";

const CUTS = { symbol: "By symbol", hour: "By hour opened", held: "By time held", side: "Long or short", tag: "By tag" } as const;
const title = (t: Trip) => (t.symbol.length > 12 ? `${t.underlying} ${nameOf(t.symbol)}` : t.symbol);
const held = (m: number) => (m < 60 ? `${Math.round(m)}m` : m < 1440 ? `${(m / 60).toFixed(1)}h` : `${(m / 1440).toFixed(1)}d`);
const when = (s: string) => new Date(s).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });

/** Total profit after each trade, in order. */
function Curve({ trips }: { trips: Trip[] }) {
  let run = 0;
  const at = [0, ...[...trips].reverse().sort((a, b) => a.closed.localeCompare(b.closed)).map((t) => (run += t.pnl))];
  const top = Math.max(...at), low = Math.min(...at), W = 600, H = 120, x = (i: number) => (i / (at.length - 1)) * W, y = (v: number) => 8 + ((top - v) / (top - low || 1)) * (H - 16);
  return <svg className="curve" viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" role="img" aria-label={`Total profit over ${trips.length} trades`}><line x1="0" x2={W} y1={y(0)} y2={y(0)} stroke="#3a4150" vectorEffect="non-scaling-stroke" /><path d={at.map((v, i) => `${i ? "L" : "M"}${x(i)} ${y(v)}`).join("")} fill="none" stroke="#5b9dff" strokeWidth="2" vectorEffect="non-scaling-stroke" /></svg>;
}

/** How you actually trade, from the fills Countersign saw. */
export default function Review({ account, version, onPick }: { account?: Account; version: number; onPick: (s: string) => void }) {
  const [d, setD] = useState<Data | null>(null);
  const [err, setErr] = useState("");
  const [cut, setCut] = useStored<keyof typeof CUTS>("cs.review.cut", "symbol");
  const [note, setNote] = useState<{ ticket: string; text: string; tags: string } | null>(null);
  const id = account?.id;
  const load = useCallback(() => { if (id) api.review(id).then(setD).catch((e) => setErr(e.message)); }, [id]);
  useEffect(load, [load, version]);
  if (!d) return <div className="desk-empty">{err || "Reading the journal…"}</div>;
  const s = d.stats;
  const save = async () => { if (!note) return; try { await api.note(note.ticket, note.text, note.tags.split(",")); setNote(null); setErr(""); load(); } catch (e) { setErr((e as Error).message); } };
  if (!s.trades) return <div className="desk-empty">No finished trades yet. Every fill Countersign sees is journaled, and buys pair with sells here.{d.orphans ? ` ${d.orphans} fill${d.orphans > 1 ? "s" : ""} closed something opened before Countersign was watching.` : ""}</div>;
  const exportCsv = () => saveCsv(`trades-${new Date().toISOString().slice(0, 10)}.csv`, [["symbol", "side", "quantity", "entry", "exit", "opened", "closed", "minutes", "profit", "percent", "tags", "notes"],
    ...d.trips.map((t) => [t.symbol, t.side, t.qty, t.entry, t.exit, t.opened, t.closed, t.minutes, t.pnl, t.pct, t.notes.flatMap((n) => n.tags).join(" "), t.notes.map((n) => n.text).join(" / ")])]);
  return (
    <div className="review">
      <div className="tiles">
        <div><i>Total</i><b className={tone(s.pnl)}>{pnl(s.pnl)}</b></div><div><i>Trades</i><b>{s.trades}</b></div><div><i>Won</i><b>{s.win_rate}%</b></div><div><i>Average win</i><b className="pos">{pnl(s.avg_win)}</b></div><div><i>Average loss</i><b className="neg">{pnl(s.avg_loss)}</b></div>
        <div title="Dollars won for each dollar lost"><i>Profit factor</i><b>{s.profit_factor ?? "—"}</b></div><div title="What an average trade makes"><i>Per trade</i><b className={tone(s.expectancy)}>{usd(s.expectancy)}</b></div><div title="The deepest fall from a high point"><i>Worst stretch</i><b>{usd(s.max_drawdown, s.max_drawdown < 10 ? 2 : 0)}</b></div>
      </div>
      <Curve trips={d.trips} />
      <div className="review-cols">
        <section>
          <div className="seg tiny">{Object.entries(CUTS).map(([k, v]) => <button key={k} type="button" className={cut === k ? "on" : ""} onClick={() => setCut(k as keyof typeof CUTS)}>{v}</button>)}</div>
          <table className="wl"><thead><tr><th /><th>Trades</th><th>Won</th><th>Per trade</th><th>Total</th></tr></thead><tbody>
            {d.by[cut].map((r) => <tr key={r.name}><td className="sym">{r.name}</td><td className="num">{r.trades}</td><td className="num">{r.win_rate}%</td><td className={`num ${tone(r.expectancy)}`}>{usd(r.expectancy)}</td><td className={`num ${tone(r.pnl)}`}>{pnl(r.pnl)}</td></tr>)}
            {!d.by[cut].length ? <tr><td className="muted small">No tags yet. Add one to a trade.</td></tr> : null}
          </tbody></table>
        </section>
        <section>
          <table className="wl"><thead><tr><th>Trade</th><th>Size</th><th>In</th><th>Out</th><th>Held</th><th>Closed</th><th>P/L</th><th>%</th><th /></tr></thead><tbody>
            {d.trips.map((t, i) => [
              <tr key={i} onClick={() => onPick(t.underlying)}><td className="sym">{title(t)} <span className="muted">{t.side}</span></td><td className="num">{t.qty}</td><td className="num">{px(t.entry)}</td><td className="num">{px(t.exit)}</td><td className="num">{held(t.minutes)}</td><td className="small muted">{when(t.closed)}</td>
                <td className={`num ${tone(t.pnl)}`}>{pnl(t.pnl)}</td><td className={`num ${tone(t.pct)}`}>{pct(t.pct, 1)}</td><td className="acts" onClick={(e) => e.stopPropagation()}>{t.ticket ? <button type="button" className="link small" onClick={() => setNote(note?.ticket === t.ticket ? null : { ticket: t.ticket!, text: "", tags: "" })}>note</button> : null}</td></tr>,
              ...t.notes.map((n, k) => <tr key={`${i}n${k}`} className="inline"><td colSpan={9} className="small muted">{n.tags.map((g) => <span key={g} className="tag">{g}</span>)} {n.text}</td></tr>),
              note && note.ticket === t.ticket && d.trips.findIndex((x) => x.ticket === t.ticket) === i ? <tr key={`${i}e`} className="inline"><td colSpan={9}><form className="row gap" onSubmit={(e) => { e.preventDefault(); save(); }}><input autoFocus className="grow" aria-label="Note" placeholder="What happened?" value={note.text} onChange={(e) => setNote({ ...note, text: e.target.value })} /><input aria-label="Tags" placeholder="tags, with commas" value={note.tags} onChange={(e) => setNote({ ...note, tags: e.target.value })} /><button type="submit" className="chip">Add</button></form></td></tr> : null,
            ])}
          </tbody></table>
          {err ? <div className="bad small">{err}</div> : null}
        </section>
      </div>
      <p className="muted small pad-x"><button type="button" className="link" onClick={exportCsv}>Export as CSV</button> · First bought, first sold, from fills this program journaled. Commissions, and trades made elsewhere or while it wasn't running, aren't here.{d.orphans ? ` ${d.orphans} fill${d.orphans > 1 ? "s" : ""} closed something it never saw opened.` : ""}</p>
    </div>
  );
}
