import { askText, askYes } from "./Ask";
import { useStored } from "./stored";

type Saved = Record<string, Record<string, string>>;
const mine = (k: string) => k.startsWith("cs.") && !/^cs\.(layouts|account|symbol|setup|draws\.)/.test(k);

/** Named arrangements: workspace, charts, intervals, studies, lists and columns. Drawings and the account stay put. */
export default function Layouts() {
  const [all, setAll] = useStored<Saved>("cs.layouts", {});
  const now = () => Object.fromEntries(Object.keys(localStorage).filter(mine).map((k) => [k, localStorage.getItem(k)!]));
  const load = (name: string) => {
    Object.keys(localStorage).filter(mine).forEach((k) => localStorage.removeItem(k));
    Object.entries(all[name]).forEach(([k, v]) => localStorage.setItem(k, v));
    location.reload();
  };
  const act = async (v: string) => {
    if (v === "+") { const n = (await askText("Name this layout"))?.trim().slice(0, 40); if (n) setAll({ ...all, [n]: now() }); }
    else if (v.startsWith("-")) { const n = v.slice(1); if (await askYes(`Delete the layout ${n}?`)) { const { [n]: _, ...rest } = all; setAll(rest); } }
    else if (v) load(v.slice(1));
  };
  return (
    <select className="layouts" aria-label="Layouts" value="" onChange={(e) => act(e.target.value)}>
      <option value="">Layouts</option>
      {Object.keys(all).map((n) => <option key={n} value={`=${n}`}>{n}</option>)}
      <option value="+">Save this layout…</option>
      {Object.keys(all).length ? <optgroup label="Delete">{Object.keys(all).map((n) => <option key={n} value={`-${n}`}>{n}</option>)}</optgroup> : null}
    </select>
  );
}
