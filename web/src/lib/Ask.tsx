import { useEffect, useRef, useState } from "react";

interface Question { text: string; kind: "text" | "yes" | "tell"; start: string; answer: (v: string | null) => void }
let show: (q: Question) => void = () => undefined;
const ask = (kind: Question["kind"], text: string, start = "") => new Promise<string | null>((answer) => show({ kind, text, start, answer }));

/** Our own prompt, confirm and alert: a desktop window has none of the browser's. */
export const askText = (text: string, start = "") => ask("text", text, start);
export const askYes = async (text: string) => (await ask("yes", text)) != null;
export const tell = (text: string) => ask("tell", text);

export default function Ask() {
  const [q, setQ] = useState<Question | null>(null);
  const [v, setV] = useState("");
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => { show = (next) => { setV(next.start); setQ((old) => { old?.answer(null); return next; }); }; }, []);
  useEffect(() => { if (q && !box.current?.open) box.current?.showModal(); }, [q]);
  const done = (a: string | null) => { q?.answer(a); setQ(null); };
  if (!q) return null;
  return (
    <dialog ref={box} className="ask" aria-label={q.text} onCancel={(e) => { e.preventDefault(); done(null); }}>
      <form onSubmit={(e) => { e.preventDefault(); done(v); }}>
        <p>{q.text}</p>
        {q.kind === "text" ? <input autoFocus aria-label="Answer" value={v} onChange={(e) => setV(e.target.value)} onFocus={(e) => e.target.select()} /> : null}
        <div className="row gap"><span className="grow" />
          {q.kind !== "tell" ? <button type="button" className="btn" onClick={() => done(null)}>Cancel</button> : null}
          <button type="submit" className="btn primary" autoFocus={q.kind !== "text"}>OK</button>
        </div>
      </form>
    </dialog>
  );
}
