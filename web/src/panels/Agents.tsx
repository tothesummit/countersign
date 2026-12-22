import { useCallback, useEffect, useState } from "react";
import { api, type Account, type AgentRow, type Compiled } from "../api";
import { askYes } from "../lib/Ask";
import { clock } from "../lib/format";

const EXAMPLES = [
  "Alert me if SPY closes below its 50-day",
  "Tell me if NVDA rises above 140",
  "Tell me if anything I own closes 8% below cost, don't sell",
  "Whenever QQQ drops 2% from yesterday's close, buy $500 of QQQ",
];

function triggerWords(t: Record<string, any>): string {
  const what = (t.symbol === "*" ? "Anything you hold" : t.symbol) + (t.account ? ` in ${t.account}` : "");
  const op = (t.op ?? "").replace("closes_", "").replace(/_/g, " "), on = t.type === "ma_close" || t.on_close ? "daily close " : "";
  if (t.type === "price") return `${what} ${on}${op} ${t.value}`;
  if (t.type === "ma_close") return `${what} ${on}${op} its ${t.length}-day ${t.ma.toUpperCase()}`;
  if (t.type === "pct_move") return `${what} ${on}${op} ${t.pct > 0 ? "+" : ""}${t.pct}% from ${t.basis === "prev_close" ? "the prior close" : "your cost"}`;
  if (t.type === "schedule") return `${t.month_day ? `day ${t.month_day} of every month` : t.days.join(", ")} at ${t.time} New York`;
  return JSON.stringify(t);
}

/** Account names in place of their ids. */
const named = (s: string, accounts: Account[]) => accounts.reduce((x, a) => x.replaceAll(a.id, a.label), s);

function sizeWords(q: { kind: string; value: number }): string {
  const v = +q.value.toFixed(2);
  return { shares: `${v} shares of`, notional: `$${v} of`, percent_of_position: `${v}% of your`, percent_of_account: `${v}% of the account in` }[q.kind] ?? "";
}

/** Where a broker order could do the job while this machine sleeps. */
function brokerNative(spec: Record<string, any>): string | null {
  const t = spec.trigger, k = spec.action?.ticket;
  if (t?.type === "price" && k && k.side === "sell" && t.op === "drops_below") return `A stop order at ${t.value} placed at the broker would do this without your machine.`;
  if (t?.type === "price" && k && k.side === "buy" && t.op === "rises_above") return `A buy stop at ${t.value} placed at the broker would do this without your machine.`;
  if (t?.type === "price" && k && k.side === "buy" && t.op === "drops_below") return `A buy limit at ${t.value} placed at the broker would do this without your machine.`;
  return null;
}

function Spec({ spec, accounts }: { spec: Record<string, any>; accounts: Account[] }) {
  const k = spec.action?.ticket;
  const acct = accounts.find((a) => a.id === k?.account);
  return (
    <dl className="spec">
      <div><dt>Trigger</dt><dd>{named(triggerWords(spec.trigger), accounts)}</dd></div>
      <div><dt>Mode</dt><dd>{spec.mode === "whenever" ? "every time it happens" : "once"}</dd></div>
      {spec.action?.alert_only ? <div><dt>Action</dt><dd>Alert only. It cannot place orders.</dd></div> : k ? (
        <div><dt>Ticket</dt><dd>{k.side} {sizeWords(k.quantity)} {k.symbol} {k.order_type === "limit" ? `limit ${k.limit}` : "at market"} · {k.tif} · {acct?.label ?? k.account}</dd></div>
      ) : null}
      <div><dt>Caps</dt><dd>{spec.caps?.max_fires_per_day ?? 1}/day{spec.caps?.max_notional_per_fire ? ` · at most $${spec.caps.max_notional_per_fire} per fire` : ""}</dd></div>
    </dl>
  );
}

/**
 * English → a typed agent with your own model key. Agents start paused. Preview evaluates the
 * trigger while Countersign runs and journals what it would have sent. An agent never routes.
 */
export default function Agents({ accounts, model, version }: { accounts: Account[]; model: { provider: string; model: string }; version: number }) {
  const [text, setText] = useState("");
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState<Compiled | null>(null);
  const [err, setErr] = useState("");
  const [rows, setRows] = useState<AgentRow[]>([]);
  const [open, setOpen] = useState<string | null>(null);

  const load = useCallback(() => api.agents().then(setRows).catch(() => undefined), []);
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [load, version]);

  const compile = async (t = text) => {
    if (!t.trim()) return;
    setBusy(true); setErr(""); setDraft(null); setAnswer("");
    try { setDraft(await api.compile(t)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  // An answer becomes the next line of the instruction, so the saved words hold the whole exchange
  const reply = () => { if (!answer.trim()) return; const t = `${text.trim()}\n${answer.trim()}`; setText(t); compile(t); };
  const save = async () => {
    if (!draft?.spec || draft.questions.length) return;
    try { await api.saveAgent(draft.spec); setDraft(null); setText(""); load(); } catch (e) { setErr((e as Error).message); }
  };
  const state = async (id: string, s: string) => { try { await api.agentState(id, s); load(); } catch (e) { setErr((e as Error).message); } };

  return (
    <div className="agents">
      <div className="compose">
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={Math.min(5, Math.max(2, text.split("\n").length))} placeholder="Describe a standing instruction in plain English"
          onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) compile(); }} aria-label="Agent instruction" />
        <div className="row gap">
          <button type="button" className="btn primary" disabled={busy || !text.trim()} onClick={() => compile()}>{busy ? "Compiling…" : "Compile"}</button>
          <span className="muted small grow">with {model.provider === "stub" ? "the built-in reader (no model key)" : `${model.provider}: ${model.model}`}</span>
        </div>
        {!text && !draft ? <div className="examples">{EXAMPLES.map((x) => <button key={x} type="button" className="chip" onClick={() => { setText(x); compile(x); }}>{x}</button>)}</div> : null}
      </div>
      {err ? <div className="bad small">{err}</div> : null}
      {draft ? (
        <div className="card draft">
          <div className="card-head"><b>{draft.kind === "order" ? "That's a one-off order" : draft.spec?.name ?? (draft.questions.length ? "One more thing" : "Draft")}</b><span className="tag">proposal · {draft.model === "stub" ? "built-in reader" : draft.model}</span></div>
          {draft.kind === "order" ? <p className="small">Use the ticket's “Or type it” box for one-off orders. Agents are for standing instructions.</p> : null}
          {draft.spec && !draft.errors.length ? <><p className="small">{named(draft.description ?? "", accounts)}</p><Spec spec={draft.spec} accounts={accounts} /></> : null}
          {draft.errors.length ? <ul className="bad small">{draft.errors.map((x) => <li key={x}>{x}</li>)}</ul> : null}
          {draft.assumptions.length ? <><div className="label">Assumed</div><ul className="small">{draft.assumptions.map((x) => <li key={x}>{x}</li>)}</ul></> : null}
          {draft.questions.length ? <><div className="label">Questions</div><ul className="small warn">{draft.questions.map((x) => <li key={x}>{x}</li>)}</ul>
            <div className="row gap"><input className="grow" value={answer} onChange={(e) => setAnswer(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") reply(); }} placeholder="Answer, or reword it above" aria-label="Answer" />
              <button type="button" className="btn" disabled={busy || !answer.trim()} onClick={reply}>Answer</button></div></> : null}
          <div className="row gap">
            <button type="button" className="btn primary" disabled={draft.kind !== "agent" || !draft.spec || draft.errors.length > 0 || draft.questions.length > 0} onClick={save}>Save, paused</button>
            <button type="button" className="btn" onClick={() => setDraft(null)}>Discard</button>
          </div>
        </div>
      ) : null}

      <div className="label">Agents <span className="muted">· run only while Countersign runs and this machine is awake</span></div>
      {!rows.length ? <p className="muted small">No agents yet.</p> : null}
      {rows.map((a) => {
        const s = a.spec, rt = a.runtime, lc = rt.last_check, native = brokerNative(s);
        return (
          <div key={s.id} className={`card agent ${s.state}`}>
            <div className="card-head">
              <b title={s.prompt}>{s.name}</b>
              <div className="seg tiny">
                <button type="button" className={s.state === "paused" ? "on" : ""} onClick={() => state(s.id, "paused")}>Paused</button>
                <button type="button" className={s.state === "preview" ? "on" : ""} onClick={() => state(s.id, "preview")}>Preview</button>
                <button type="button" disabled title="Not built: an agent previews, it never routes">Armed</button>
              </div>
            </div>
            <p className="small">{named(a.description ?? a.errors.join("; "), accounts)}</p>
            <div className="muted small said">“{s.prompt}”</div>
            {s.state === "preview" && lc ? <div className="small mono">checked {clock(lc.at)} · {lc.note || (lc.relation ?? "")}</div> : null}
            {rt.error ? <div className="bad small">{rt.error}</div> : null}
            <div className="muted small">Triggers run only while this machine is awake.{native ? ` ${native}` : ""}</div>
            <div className="row gap">
              <button type="button" className="link small" onClick={() => setOpen(open === s.id ? null : s.id)}>{open === s.id ? "Hide" : "Preview log"} ({rt.log?.length ?? 0})</button>
              <span className="grow" />
              <button type="button" className="link small" onClick={async () => { if (await askYes(`Delete agent ${s.name}?`)) api.delAgent(s.id).then(load); }}>Delete</button>
            </div>
            {open === s.id ? (
              <>
                <Spec spec={s} accounts={accounts} />
                <ul className="log">
                  {[...(rt.log ?? [])].reverse().map((f, i) => (
                    <li key={i}><span className="mono">{clock(f.at)}</span> {f.symbol ? `${f.symbol} ` : ""}<b className={f.result === "would_send" ? "pos" : f.result === "blocked" || f.result === "capped" ? "warn" : ""}>{f.result.replace("_", " ")}</b> {f.summary ?? ""} {f.sizing ? `· ${f.sizing}` : ""} {f.why ? `· ${f.why}` : ""} <span className="muted">{f.note}</span></li>
                  ))}
                  {!rt.log?.length ? <li className="muted">Nothing yet. In preview, every fire lands here and in the journal.</li> : null}
                </ul>
              </>
            ) : null}
          </div>
        );
      })}
    </div>
  );
}
