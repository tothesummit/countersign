import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Account, type Preview } from "../api";
import { pct, usd } from "../lib/format";

interface Pending { summary: string; preview?: Preview; confirm: string; run: () => Promise<string> }
export interface Desk {
  pending: Pending | null; left: number; busy: boolean; note: { text: string; bad: boolean } | null;
  propose: (ask: () => Promise<Preview>) => void;
  ask: (summary: string, confirm: string, run: () => Promise<string>) => void;
  tell: (text: string, bad?: boolean) => void; go: () => void; clear: () => void;
}

/**
 * Every order action passes through here. A preview is shown first, with the gate's result, and
 * only the Send button acts on it. There is no auto-send: every send is a click.
 */
export function useDesk(onDone: () => void): Desk {
  const [pending, setPending] = useState<Pending | null>(null);
  const [left, setLeft] = useState(0);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Desk["note"]>(null);
  const turn = useRef(0);               // an answer to a request since replaced is dropped

  useEffect(() => {
    if (!pending) return;
    const t = setInterval(() => setLeft((s) => {
      if (s <= 1) { setPending(null); setNote({ text: "The preview expired. Preview again.", bad: true }); }
      return s - 1;
    }), 1000);
    return () => clearInterval(t);
  }, [pending]);

  const act = useCallback(async (run: () => Promise<string>) => {
    setBusy(true);
    try { setNote({ text: await run(), bad: false }); setPending(null); }
    catch (e) {
      const err = e as Error & { status?: number };
      setNote({ text: err.message, bad: true });
      if (err.status !== 423) setPending(null);       // execution off: keep the ticket so it can still be sent
    } finally { setBusy(false); onDone(); }
  }, [onDone]);

  const propose = useCallback(async (askApi: () => Promise<Preview>) => {
    const mine = ++turn.current;
    setBusy(true); setNote(null); setPending(null);
    try {
      const p = await askApi();
      if (mine !== turn.current) return;
      const send = async () => {
        const r = await api.send(p.token!);
        return `Sent: ${r.summary}. ${r.order_id ? `Order ${r.order_id}, ` : ""}${r.status}${r.detail ? ` (${r.detail})` : ""}.`;
      };
      setPending({ summary: p.summary, preview: p, confirm: `Send to ${p.broker_name}`, run: send });
      setLeft(p.expires_s);
    } catch (e) {
      if (mine === turn.current) setNote({ text: (e as Error).message, bad: true });
    } finally { if (mine === turn.current) setBusy(false); }
  }, []);

  const ask = useCallback((summary: string, confirm: string, run: () => Promise<string>) => {
    turn.current++; setNote(null); setBusy(false); setPending({ summary, confirm, run }); setLeft(60);
  }, []);
  const clear = useCallback(() => { turn.current++; setPending(null); setNote(null); setBusy(false); }, []);
  const tell = useCallback((text: string, bad = true) => { turn.current++; setPending(null); setBusy(false); setNote({ text, bad }); }, []);
  return { pending, left, busy, note, propose, ask, tell, clear, go: () => { if (pending) act(pending.run); } };
}

/** The approval panel, pinned bottom-right. Nothing routes without its Send button. */
export function Approval({ desk, accounts, halted, onChanged }: { desk: Desk; accounts: Account[]; halted: boolean; onChanged: () => void }) {
  const { pending, note, busy, left } = desk, p = pending?.preview;
  const acct = p ? accounts.find((a) => a.id === p.intent.account) : undefined;
  const [typed, setTyped] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") desk.clear(); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [desk]);
  useEffect(() => { setTyped(""); setErr(""); }, [p?.ticket]);

  const execOff = p && acct && !acct.execution;
  const canSend = !busy && !halted && (!p || (p.token && !execOff));
  const turnOn = async () => {
    try { await api.execution(acct!.id, true, typed); setErr(""); onChanged(); }
    catch (e) { setErr((e as Error).message); }
  };

  return (
    <section className="approval" aria-label="Approval">
      <header className="approval-head">
        <span>Approval</span>
        {pending ? <span className={`count ${left <= 10 ? "low" : ""}`}>{left}s</span> : null}
      </header>
      {!pending && !note && !busy ? (
        <p className="muted small">Nothing to approve. Stage an order on the ladder, the ticket or the chart, and it lands here with your rules' verdict. Nothing routes until you press Send.</p>
      ) : null}
      {busy && !pending ? <p className="muted">Checking…</p> : null}
      {pending ? (
        <div className="approval-body">
          <div className="summary">{pending.summary}</div>
          {execOff ? (
            <div className="exec-off">
              <div>Execution is off for <b>{acct!.label}</b>. Every account starts that way.</div>
              <label className="small muted">Type <b>{acct!.label}</b> to turn it on
                <input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={acct!.label} aria-label="Type the account name" />
              </label>
              <button type="button" className="btn" disabled={typed.trim() !== acct!.label} onClick={turnOn}>Turn on execution</button>
              {err ? <div className="bad small">{err}</div> : null}
            </div>
          ) : null}
          {p ? (
            <>
              {p.option ? <dl className="numbers">
                <div><dt>{(p.value ?? 0) >= 0 ? "You pay" : "You collect"}</dt><dd>{usd(Math.abs(p.value ?? 0))}</dd></div>
                <div><dt>Cash after</dt><dd>{usd(p.cash_after)}</dd></div>
                <div><dt>Most you can lose</dt><dd>{p.option.max_loss == null ? "no limit" : usd(p.option.max_loss, 0)}</dd></div>
                <div><dt>Most you can make</dt><dd>{p.option.max_gain == null ? "open" : usd(p.option.max_gain, 0)}</dd></div>
                <div><dt>Breaks even</dt><dd>{p.option.breakevens.length ? p.option.breakevens.map((x) => x.toFixed(2)).join(", ") : "—"}</dd></div>
                <div><dt>Chance of profit</dt><dd>{p.option.chance != null ? `~${Math.round(p.option.chance * 100)}%` : "—"}</dd></div>
              </dl> : <dl className="numbers">
                <div><dt>Order total</dt><dd>{usd(p.value)}</dd></div>
                <div><dt>Cash after</dt><dd>{usd(p.cash_after)}</dd></div>
                <div title="From the entry for a new position; from the last price for one you hold"><dt>Loss at stop</dt><dd>{p.loss_at_stop != null ? usd(p.loss_at_stop) : "no stop"}</dd></div>
                <div><dt>Stop distance</dt><dd>{p.stop_distance != null ? pct(p.stop_distance) : "—"}</dd></div>
                <div><dt>Of account</dt><dd>{p.pct_of_account != null ? `${p.pct_of_account.toFixed(1)}%` : "—"}</dd></div>
                <div><dt>Commission</dt><dd>{p.broker.commission != null ? usd(p.broker.commission) : "—"}</dd></div>
              </dl>}
              <ul className="checks">
                {p.gate.checks.map((c) => <li key={c.name} className={c.ok ? "ok" : "bad"}><span>{c.ok ? "✓" : "✕"}</span>{c.detail}</li>)}
              </ul>
              {p.broker.rejects.map((r) => <div key={r} className="bad">{p.broker_name} would reject this: {r}</div>)}
              {p.gate.cautions.map((c) => <div key={c} className="warn">⚠ {c}</div>)}
              {p.broker.warnings.map((c) => <div key={c} className="warn">⚠ {c}</div>)}
              {p.broker.notes.map((n) => <div key={n} className="muted small">{n}</div>)}
              <div className="muted small said">“{p.intent.text}”</div>
            </>
          ) : null}
          {halted ? <div className="bad">Halted: nothing sends until you clear it.</div> : null}
          <div className="row gap send-row">
            {p && !p.token ? <div className="bad grow">Blocked: {p.gate.passed ? "the broker would reject it" : "your rules stop this order"}.</div> :
              <button type="button" className="btn primary grow" disabled={!canSend} onClick={desk.go}>{pending.confirm}</button>}
            <button type="button" className="btn" onClick={desk.clear}>Cancel</button>
          </div>
        </div>
      ) : null}
      {note ? <div className={`note ${note.bad ? "bad" : "good"}`} role="status">{note.text}</div> : null}
    </section>
  );
}
