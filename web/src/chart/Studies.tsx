import { useState } from "react";
import { api, type Library, type Study } from "../api";
import Formula from "../lib/Formula";

/** Pick studies, or write one. Every built-in is a formula you can open, change and keep as your own. */
export default function Studies({ on, onChange, lib, onLib, onClose }: {
  on: Study[]; onChange: (s: Study[]) => void; lib: Library; onLib: () => void; onClose: () => void;
}) {
  const [find, setFind] = useState("");
  const [edit, setEdit] = useState<Study | null>(null);
  const [err, setErr] = useState("");
  const has = (s: Study) => on.some((x) => x.name === s.name);
  const toggle = (s: Study) => onChange(has(s) ? on.filter((x) => x.name !== s.name) : [...on, s]);
  const isMine = (s: Study) => lib.mine.studies.some((x) => x.name === s.name);

  const keep = async (studies: Study[]) => { await api.saveLibrary({ ...lib.mine, studies }); onLib(); };
  const save = async () => {
    if (!edit) return;
    const name = edit.name.trim() || "My study";
    const s = { ...edit, name: lib.builtin.studies.some((x) => x.name === name) ? `${name} (mine)` : name };
    try {
      await keep([...lib.mine.studies.filter((x) => x.name !== s.name), s]);
      onChange([...on.filter((x) => x.name !== s.name), s]);
      setEdit(null); setErr("");
    } catch (e) { setErr((e as Error).message); }
  };
  const row = (s: Study) => (
    <li key={s.name}>
      <label className="check grow"><input type="checkbox" checked={has(s)} onChange={() => toggle(s)} />{s.name}</label>
      <button type="button" className="link small" onClick={() => { setEdit(s); setErr(""); }}>{isMine(s) ? "edit" : "copy"}</button>
      {isMine(s) ? <button type="button" className="x" aria-label={`Delete ${s.name}`} onClick={() => { onChange(on.filter((x) => x.name !== s.name)); keep(lib.mine.studies.filter((x) => x.name !== s.name)); }}>×</button> : null}
    </li>
  );
  const match = (s: Study) => s.name.toLowerCase().includes(find.toLowerCase());
  return (
    <div className="pop studies-pop" role="dialog" aria-label="Studies">
      <div className="row gap"><b className="grow">{edit ? "Write a study" : "Studies"}</b><button type="button" className="x" aria-label="Close" onClick={edit ? () => setEdit(null) : onClose}>×</button></div>
      {edit ? (
        <>
          <input aria-label="Study name" placeholder="Name" value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} />
          <Formula lib={lib} rows={5} value={edit.formula} placeholder="ema(close, 9), ema(close, 21)" onChange={(formula) => setEdit({ ...edit, formula })} />
          <p className="muted small">End in up to six values, separated by commas, to draw several lines.</p>
          <label className="check"><input type="checkbox" checked={edit.pane === "own"} onChange={(e) => setEdit({ ...edit, pane: e.target.checked ? "own" : "price" })} />Draw in its own strip below</label>
          {err ? <div className="bad small">{err}</div> : null}
          <button type="button" className="btn primary" disabled={!edit.formula.trim()} onClick={save}>Save and draw</button>
        </>
      ) : (
        <>
          <input autoFocus placeholder="Find a study" aria-label="Find a study" value={find} onChange={(e) => setFind(e.target.value)} />
          <ul>{lib.mine.studies.filter(match).map(row)}{lib.builtin.studies.filter(match).map(row)}</ul>
          <button type="button" className="btn" onClick={() => setEdit({ name: "", formula: "", pane: "price", style: [], levels: [] })}>Write your own</button>
        </>
      )}
    </div>
  );
}
