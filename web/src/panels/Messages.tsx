import { useEffect, useState } from "react";
import { api } from "../api";
import { clock } from "../lib/format";
import { useStored } from "../lib/stored";

type Row = Awaited<ReturnType<typeof api.notices>>[number];
const KINDS: Record<string, string[]> = { All: [], Alerts: ["alert"], Orders: ["sent", "fill", "reject", "unclear", "refused"], Agents: ["agent_preview"] };
const words = (r: Row): string => r.text ?? (r.event === "sent" ? `Sent: ${r.summary}` : r.event === "halt" ? (r.on ? `Halted ${r.reason ?? ""}` : "Halt cleared") : r.event === "unclear" ? `UNCLEAR: ${r.error}. Check working orders.` : r.event === "refused" ? `Refused: ${r.error}` : r.event === "agent_preview" ? `${r.agent} ${String(r.result).replace("_", " ")}: ${r.summary ?? r.why ?? ""}` : `${r.event} ${r.symbol ?? ""}`);
const dayOf = (at: string) => new Date(at).toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" });

export const useMessages = (version: number) => {
  const [rows, setRows] = useState<Row[]>([]);
  const [read, setRead] = useStored("cs.read", "");
  useEffect(() => { const load = () => { api.notices().then(setRows).catch(() => undefined); }; load(); const t = setInterval(load, 10_000); return () => clearInterval(t); }, [version]);
  return { rows, read, unread: rows.filter((r) => r.at > read).length, markRead: () => setRead(rows[0]?.at ?? read) };
};

/** What happened, newest first. It reads the journal, so closing the page loses nothing. */
export default function Messages({ board, onPick }: { board: ReturnType<typeof useMessages>; onPick: (s: string) => void }) {
  const [kind, setKind] = useStored("cs.board", "All");
  const [find, setFind] = useState("");
  const rows = board.rows.filter((r) => (!KINDS[kind]?.length || KINDS[kind].includes(r.event)) && words(r).toLowerCase().includes(find.toLowerCase()));
  let day = "";
  return (
    <div className="messages">
      <div className="row gap">
        <div className="seg tiny grow">{Object.keys(KINDS).map((k) => <button key={k} type="button" className={kind === k ? "on" : ""} onClick={() => setKind(k)}>{k}</button>)}</div>
        <button type="button" className="link small" disabled={!board.unread} onClick={board.markRead}>{board.unread ? `Mark ${board.unread} read` : "All read"}</button>
      </div>
      <input aria-label="Search messages" placeholder="Search" value={find} onChange={(e) => setFind(e.target.value)} />
      <ul className="jlist">
        {rows.map((r, i) => {
          const d = dayOf(r.at), head = d !== day;
          day = d;
          return [
            head ? <li key={`d${i}`} className="day">{d}</li> : null,
            <li key={i} className={`ev-${r.event} ${r.at > board.read ? "unread" : ""}`} onClick={() => { const s = r.underlying ?? r.symbol; if (s) onPick(s); }}>
              <span className="mono muted">{clock(r.at).slice(0, 5)}</span><span className="grow">{words(r)}</span>
            </li>,
          ];
        })}
        {!rows.length ? <li className="muted small">Nothing yet. Alerts, fills and rejects land here.</li> : null}
      </ul>
    </div>
  );
}
