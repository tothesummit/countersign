import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Library, type Named, type Quote } from "../api";
import { askText, askYes } from "../lib/Ask";
import Formula from "../lib/Formula";
import { SYMBOL, pct, px, short, tone } from "../lib/format";
import { useStored } from "../lib/stored";

export type List = { name: string; symbols: string[] };
type Sort = { by: string; down: boolean } | null;

/** One list pane. Two sit side by side on the desk; the one you last touched answers the arrow keys. */
export default function Watchlist({ slot, lists, onLists, held, quotes, symbol, onPick, onShow, active, onActive, lib, onLib }: {
  slot: number; lists: List[]; onLists: (l: List[]) => void; held: string[]; quotes: Record<string, Quote>; symbol: string; onPick: (s: string) => void;
  onShow: (slot: number, s: string[]) => void; active: boolean; onActive: () => void; lib: Library | null; onLib: () => void;
}) {
  const [name, setName] = useStored(`cs.list.${slot}`, slot ? "Held" : lists[0]?.name ?? "Main");
  const [sort, setSort] = useStored<Sort>(`cs.sort.${slot}`, null);
  const [shown, setShown] = useStored<string[]>(`cs.cols.${slot}`, ["RVol"]);
  const [find, setFind] = useState("");
  const [menu, setMenu] = useState(false);
  const [draft, setDraft] = useState<Named>({ name: "", formula: "" });
  const [err, setErr] = useState("");
  const [vals, setVals] = useState<Record<string, (number | null)[]>>({});
  const body = useRef<HTMLDivElement>(null);

  const i = lists.findIndex((l) => l.name === name);
  const isHeld = name === "Held" || i < 0;
  const symbols = isHeld ? held : lists[i].symbols;
  const key = symbols.join(",");
  useEffect(() => { onShow(slot, symbols); }, [key]); // eslint-disable-line

  const all = useMemo(() => [...(lib?.builtin.columns ?? []), ...(lib?.mine.columns ?? [])], [lib]);
  const cols = useMemo(() => shown.map((n) => all.find((c) => c.name === n)).filter((c): c is Named => !!c), [shown, all]);
  const formulas = JSON.stringify(cols.map((c) => c.formula));
  useEffect(() => {
    setVals({});
    if (!symbols.length || !cols.length) return;
    let live = true;
    const load = () => api.evaluate(symbols, "D", JSON.parse(formulas)).then((d) => live && setVals(d.rows)).catch(() => undefined);
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, 30_000);
    return () => { live = false; clearInterval(t); };
  }, [key, formulas]); // eslint-disable-line

  const rows = useMemo(() => {
    const value = (s: string): string | number | null | undefined => !sort ? null : sort.by === "Symbol" ? s : sort.by === "Last" ? quotes[s]?.last : sort.by === "Day" ? quotes[s]?.change_pct : vals[s]?.[cols.findIndex((c) => c.name === sort.by)];
    const out = symbols.filter((s) => s.includes(find.trim().toUpperCase()));
    if (!sort) return out;
    return [...out].sort((a, b) => {
      const x = value(a), y = value(b);
      if (x == null || y == null) return x == null && y == null ? 0 : x == null ? 1 : -1;       // unknowns sink either way
      return (x < y ? -1 : x > y ? 1 : 0) * (sort.down ? -1 : 1);
    });
  }, [key, find, sort, quotes, vals, cols]); // eslint-disable-line

  // Arrow keys flip through the active list, whatever order it is sorted in
  useEffect(() => {
    if (!active) return;
    const k = (e: KeyboardEvent) => {
      if ((e.key !== "ArrowDown" && e.key !== "ArrowUp") || /TEXTAREA|SELECT/.test((e.target as HTMLElement).tagName) || !rows.length) return;
      if ((e.target as HTMLElement).tagName === "INPUT" && !body.current?.parentElement?.contains(e.target as Node)) return;
      e.preventDefault();
      const at = rows.indexOf(symbol), d = e.key === "ArrowDown" ? 1 : -1;
      const next = rows[at < 0 ? 0 : (at + d + rows.length) % rows.length];
      onPick(next);
      body.current?.querySelector(`[data-s="${CSS.escape(next)}"]`)?.scrollIntoView({ block: "nearest" });
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [active, rows, symbol, onPick]);

  const typed = find.trim().toUpperCase(), fresh = SYMBOL.test(typed) && !symbols.includes(typed);
  const many = find.toUpperCase().split(/[\s,;]+/).filter((s) => SYMBOL.test(s));      // a pasted list
  const put = (next: string[]) => onLists(lists.map((l, k) => (k === i ? { ...l, symbols: next } : l)));
  const head = (by: string, label = by) => (
    <th key={by} aria-sort={sort?.by === by ? (sort.down ? "descending" : "ascending") : "none"}><button type="button" title={all.find((c) => c.name === by)?.formula}
      onClick={() => setSort(sort?.by !== by ? { by, down: by !== "Symbol" } : sort.down === (by !== "Symbol") ? { by, down: !sort.down } : null)}>{label}{sort?.by === by ? (sort.down ? " ↓" : " ↑") : ""}</button></th>
  );
  const addColumn = async () => {
    try {
      const c = { name: draft.name.trim() || draft.formula.slice(0, 12), formula: draft.formula };
      await api.saveLibrary({ ...lib!.mine, columns: [...lib!.mine.columns.filter((x) => x.name !== c.name), c] });
      onLib(); setShown([...new Set([...shown, c.name])]); setDraft({ name: "", formula: "" }); setErr("");
    } catch (e) { setErr((e as Error).message); }
  };

  return (
    <section className={`panel list ${active ? "active" : ""}`} onMouseDown={onActive} onFocus={onActive}>
      <header className="panel-head">
        <select aria-label={`List ${slot + 1}`} value={isHeld ? "Held" : name} onChange={(e) => setName(e.target.value)}>
          {lists.map((l) => <option key={l.name}>{l.name}</option>)}<option>Held</option>
        </select>
        <span className="muted small grow">{symbols.length}</span>
        <button type="button" className={`chip ${menu ? "on" : ""}`} onClick={() => setMenu(!menu)} aria-label="List settings">⋯</button>
      </header>
      {menu ? (
        <div className="pop">
          <div className="row gap"><b className="grow">Columns</b><button type="button" className="x" aria-label="Close" onClick={() => setMenu(false)}>×</button></div>
          {all.map((c) => <div key={c.name} className="row gap"><label className="check grow" title={c.formula}><input type="checkbox" checked={shown.includes(c.name)} onChange={() => setShown(shown.includes(c.name) ? shown.filter((x) => x !== c.name) : [...shown, c.name])} />{c.name}</label>
            {lib?.mine.columns.includes(c) ? <button type="button" className="x" aria-label={`Delete column ${c.name}`} onClick={async () => { await api.saveLibrary({ ...lib.mine, columns: lib.mine.columns.filter((x) => x !== c) }); onLib(); }}>×</button> : null}</div>)}
          <div className="label">New column, on daily bars</div>
          <input placeholder="Name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} aria-label="Column name" />
          <Formula lib={lib} rows={2} value={draft.formula} onChange={(formula) => setDraft({ ...draft, formula })} placeholder="roc(close, 20)" />
          {err ? <div className="bad small">{err}</div> : null}
          <button type="button" className="btn" disabled={!draft.formula.trim()} onClick={addColumn}>Add column</button>
          <div className="label">Lists</div>
          <div className="row gap">
            <button type="button" className="chip" onClick={async () => { const n = (await askText("New list's name"))?.trim(); if (n && n !== "Held" && !lists.some((l) => l.name === n)) { onLists([...lists, { name: n, symbols: [] }]); setName(n); } }}>New list</button>
            {!isHeld ? <button type="button" className="chip" onClick={async () => { if (await askYes(`Delete the list ${name}?`)) { onLists(lists.filter((_, k) => k !== i)); setName("Held"); } }}>Delete {name}</button> : null}
            <button type="button" className="chip" disabled={!symbols.length} onClick={() => navigator.clipboard.writeText(symbols.join(", ")).then(() => setMenu(false)).catch(() => setErr("Couldn't copy"))}>Copy symbols</button>
          </div>
        </div>
      ) : null}
      <form className="add" onSubmit={(e) => { e.preventDefault(); if (many.length > 1) { if (!isHeld) put([...new Set([...symbols, ...many])]); setFind(""); return; } if (fresh && !isHeld) put([...symbols, typed]); if (SYMBOL.test(typed)) onPick(rows[0] && !fresh ? rows[0] : typed); setFind(""); }}>
        <input value={find} onChange={(e) => setFind(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape") setFind(""); }} placeholder={isHeld ? "Find" : "Find, add, or paste a list"} aria-label="Find or add a symbol" />
        {many.length > 1 ? <span className="muted small">{isHeld ? "Pick a list to add these to" : `Enter adds ${many.length} symbols`}</span> : fresh && !rows.length ? <span className="muted small">Enter {isHeld ? "opens" : "adds"} {typed}</span> : null}
      </form>
      <div className="list-body" ref={body}>
        <table className="wl">
          <thead><tr>{head("Symbol")}{head("Last")}{head("Day", "Day %")}{cols.map((c) => head(c.name))}<th /></tr></thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s} data-s={s} className={s === symbol ? "sel" : ""} onClick={() => onPick(s)}>
                <td className="sym">{s}</td><td className="num">{px(quotes[s]?.last)}</td><td className={`num ${tone(quotes[s]?.change_pct)}`}>{pct(quotes[s]?.change_pct)}</td>
                {cols.map((c, k) => <td key={c.name} className="num">{short(vals[s]?.[k])}</td>)}
                <td>{!isHeld ? <button type="button" className="x" aria-label={`Remove ${s}`} onClick={(e) => { e.stopPropagation(); put(symbols.filter((x) => x !== s)); }}>×</button> : null}</td>
              </tr>
            ))}
            {!rows.length ? <tr><td className="muted small" colSpan={9}>{symbols.length ? "No match." : isHeld ? "Nothing held." : "Empty. Type a symbol above."}</td></tr> : null}
          </tbody>
        </table>
      </div>
    </section>
  );
}
