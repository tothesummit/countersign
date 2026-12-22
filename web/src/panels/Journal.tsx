import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { clock } from "../lib/format";

const WORDS: Record<string, string> = {
  intent: "intent", previewed: "gate + preview", approved: "approved", sent: "sent", fill: "filled", reject: "rejected",
  unclear: "UNCLEAR", refused: "refused", cancel: "cancel", cancel_all: "cancel all", execution: "execution switch", halt: "halt", alert: "alert",
  note: "note", agent_preview: "agent would", agent_saved: "agent saved", agent_state: "agent state", compiled: "compiled", alert_set: "alert set",
};

function line(r: Record<string, any>): string {
  switch (r.event) {
    case "intent": return `“${r.text}”`;
    case "previewed": return `${r.summary} · gate ${r.gate?.passed ? "passed" : "FAILED"}${r.offered ? "" : " · no token"}`;
    case "approved": return `${r.intent?.symbol ?? ""} · approval ${r.token_hash}`;
    case "sent": return `${r.summary} · order ${r.order_id ?? "?"} · ${r.status}`;
    case "fill": return `${r.side} ${r.qty} ${r.symbol} @ ${r.price}`;
    case "reject": return `${r.symbol} ${r.why ?? ""}`;
    case "execution": return `${r.account} ${r.on ? "ON" : "off"}`;
    case "halt": return r.on ? `halted ${r.reason ?? ""}` : "cleared";
    case "agent_preview": return `${r.agent}: ${r.result}${r.summary ? ` · ${r.summary}` : ""}${r.why ? ` · ${r.why}` : ""}`;
    case "agent_state": return `${r.agent} → ${r.state}`;
    case "compiled": return `“${r.text}” → ${r.kind} (${r.model})`;
    default: return r.text ?? r.summary ?? r.agent ?? r.symbol ?? "";
  }
}

/** The append-only journal: text → intent → gate → approval → ack → fills, newest first. */
export default function Journal({ version }: { version: number }) {
  const [rows, setRows] = useState<Record<string, any>[]>([]);
  const [ticket, setTicket] = useState<string | null>(null);
  const load = useCallback(() => api.journal(400).then(setRows).catch(() => undefined), []);
  useEffect(() => { load(); const t = setInterval(load, 3000); return () => clearInterval(t); }, [load, version]);
  const shown = ticket ? rows.filter((r) => r.ticket === ticket).reverse() : rows;
  return (
    <div className="journal">
      {ticket ? <div className="row gap small"><span>Ticket <span className="mono">{ticket}</span>, in order</span><span className="grow" /><button type="button" className="link" onClick={() => setTicket(null)}>All</button></div> :
        <div className="muted small">Click a row with a ticket to see its whole path.</div>}
      <ul className="jlist">
        {shown.map((r, i) => (
          <li key={i} className={`ev-${r.event}`} onClick={() => r.ticket && setTicket(r.ticket)}>
            <span className="mono muted">{clock(r.at)}</span>
            <span className="ev">{WORDS[r.event] ?? r.event}</span>
            <span className="grow">{line(r)}</span>
          </li>
        ))}
        {!shown.length ? <li className="muted small">Empty.</li> : null}
      </ul>
    </div>
  );
}
