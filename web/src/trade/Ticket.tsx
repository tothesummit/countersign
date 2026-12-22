import { useEffect, useState } from "react";
import { api, type Account, type OrderType, type Position, type Quote, type Side, type Tif, type TicketBody } from "../api";
import type { Desk } from "../approval/Desk";
import { num, pct, px, usd } from "../lib/format";
import { atr } from "../lib/atr";
import { exits, parts } from "../lib/orders";
import { useStored } from "../lib/stored";

const TYPES: [OrderType, string][] = [["market", "Market"], ["limit", "Limit"], ["stop", "Stop"], ["stop_limit", "Stop limit"], ["trailing_stop", "Trailing stop"], ["oco", "Target + stop pair"]];
const SIDES: [Side, string][] = [["buy", "Buy"], ["sell", "Sell"], ["sell_short", "Sell short"], ["buy_to_cover", "Buy to cover"]];

interface Form { side: Side; qty: string; type: OrderType; limit: string; stop: string; trail: string; trail_unit: "percent" | "value";
  tif: Tif; ext: boolean; bracket: boolean; b_stop: string; b_target: string }
const EMPTY: Form = { side: "buy", qty: "", type: "limit", limit: "", stop: "", trail: "", trail_unit: "percent", tif: "day", ext: false, bracket: false, b_stop: "", b_target: "" };

/** The order ticket. Shows total, cash after, loss at stop and stop distance before you preview. */
export default function Ticket({ symbol, quote, account, positions, desk, onSymbol, onAccount }: {
  symbol: string; quote?: Quote; account?: Account; positions: Position[]; desk: Desk; onSymbol: (s: string) => void; onAccount: (id: string) => void;
}) {
  const [f, setF] = useState<Form>(EMPTY);
  const [said, setSaid] = useState("");           // English the user typed, kept as the intent's text
  const [english, setEnglish] = useState("");
  const [compiling, setCompiling] = useState(false);
  const [notes, setNotes] = useState<string[]>([]);
  const [range, setRange] = useState<number | null>(null);
  const [by, setBy] = useStored<"shares" | "dollars" | "risk">("cs.size.by", "shares");
  const [amount, setAmount] = useState("");
  const [riskPct, setRiskPct] = useStored("cs.size.risk", "0.5");
  const set = (x: Partial<Form>) => { setF((o) => {
    const n = { ...o, ...x };
    if (n.type === "oco" && (n.side === "buy" || n.side === "sell_short")) n.side = n.side === "buy" ? "buy_to_cover" : "sell";
    return n;
  }); };

  useEffect(() => {
    let live = true;
    api.bars(symbol, "D").then((b) => { if (live) setRange(atr(b.slice(-30))); }).catch(() => setRange(null));
    return () => { live = false; };
  }, [symbol]);

  const held = positions.find((p) => p.symbol === symbol && p.account === account?.id)?.qty ?? 0;
  const buying = f.side === "buy" || f.side === "buy_to_cover";
  const opening = f.side === "buy" || f.side === "sell_short";
  const entry = num(f.limit) ?? num(f.stop) ?? (buying ? quote?.ask : quote?.bid) ?? quote?.last ?? null;
  const cash = num(amount), risk = account ? (account.value * (num(riskPct) ?? 0)) / 100 : 0;
  const stopGap = entry && f.bracket && num(f.b_stop) ? Math.abs(entry - num(f.b_stop)!) : null;
  const n = Math.floor(by === "dollars" && entry ? (cash ?? 0) / entry : by === "risk" ? (stopGap ? risk / stopGap : 0) : num(f.qty) ?? 0);
  const total = entry && n ? entry * n : null;
  const stopAt = f.bracket ? num(f.b_stop) : !opening && (f.type === "stop" || f.type === "oco") ? num(f.stop) : null;
  const loss = stopAt && entry && n ? Math.abs(entry - stopAt) * n : null;
  const dist = stopAt && entry ? (Math.abs(entry - stopAt) / entry) * 100 : null;
  const cashAfter = account && total != null ? account.cash + (buying ? -total : total) : null;
  const sign = f.side === "buy" ? 1 : -1;

  const body = (): TicketBody | null => {
    if (!account) { desk.tell("No account."); return null; }
    if (!n) { desk.tell(by === "risk" ? (stopGap ? "That risk is less than one share's distance to the stop." : "Sizing by risk needs a bracket with a stop.") : "Set a size."); return null; }
    const tg = parts(f.b_target).map(num).filter((x): x is number => x != null);
    return {
      text: said || undefined, account: account.id, symbol, side: f.side, qty: n, type: f.type, tif: f.tif,
      session: f.ext ? "extended" : "regular",
      limit: f.type === "limit" || f.type === "stop_limit" || f.type === "oco" ? num(f.limit) : null,
      stop: f.type === "stop" || f.type === "stop_limit" || f.type === "oco" ? num(f.stop) : null,
      trail: f.type === "trailing_stop" ? num(f.trail) : null, trail_unit: f.trail_unit,
      ...(f.bracket && opening ? exits(n, num(f.b_stop), tg) : {}),
    };
  };

  const compile = async () => {
    if (!english.trim()) return;
    setCompiling(true); setNotes([]);
    try {
      const out = await api.compile(english);
      if (out.kind !== "order") { setNotes(["That reads as a standing instruction. Make it an agent in the Agents panel."]); return; }
      if (!out.order || out.errors.length) { setNotes([...out.questions, ...out.errors]); return; }
      const o = out.order;
      if (o.symbol && o.symbol !== symbol) onSymbol(o.symbol);
      if (o.account !== account?.id) onAccount(o.account);
      setF({ ...EMPTY, side: o.side, qty: String(o.qty), type: o.type, limit: o.limit ? String(o.limit) : "",
        stop: o.stop ? String(o.stop) : "", tif: o.tif, bracket: !!(o.bracket_stop || o.bracket_target),
        b_stop: o.bracket_stop ? String(o.bracket_stop) : "", b_target: o.bracket_target ? String(o.bracket_target) : "" });
      setBy("shares");
      setSaid(english.trim());
      setNotes(out.assumptions);
    } catch (e) { setNotes([(e as Error).message]); } finally { setCompiling(false); }
  };

  const suggest = (price: number | null | undefined) => price ? +price.toFixed(2) : null;
  const dayLow = suggest(f.side === "buy" ? quote?.low : quote?.high);
  const atrStop = range && entry ? suggest(entry - sign * range) : null;

  return (
    <div className="ticket">
      <div className="english">
        <input value={english} onChange={(e) => setEnglish(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") compile(); }}
          placeholder="Or type it: buy 10 AAPL limit 190 stop 180" aria-label="Type an order in English" />
        <button type="button" className="btn" disabled={compiling || !english.trim()} onClick={compile}>{compiling ? "…" : "Fill"}</button>
      </div>
      {notes.length ? <ul className="notes">{notes.map((x) => <li key={x}>{x}</li>)}</ul> : null}
      {said ? <div className="muted small">From your words: “{said}” <button type="button" className="link" onClick={() => setSaid("")}>forget</button></div> : null}

      <div className="seg wide">{SIDES.map(([s, label]) => <button key={s} type="button" className={`${f.side === s ? "on" : ""} ${s.startsWith("buy") ? "b" : "s"}`} onClick={() => set({ side: s })}>{label}</button>)}</div>
      <div className="grid2">
        <label>Size by<select value={by} onChange={(e) => setBy(e.target.value as typeof by)}><option value="shares">Shares</option><option value="dollars">Dollars</option><option value="risk">What I can lose</option></select></label>
        {by === "dollars" ? <label>Dollars<input inputMode="decimal" value={amount} placeholder="1000" onChange={(e) => setAmount(e.target.value)} /><span className="muted">{n} shares</span></label> : null}
        {by === "risk" ? <label>Lose at the stop, % of account<input inputMode="decimal" value={riskPct} onChange={(e) => setRiskPct(e.target.value)} /><span className="muted">{stopGap ? `${n} shares, ${usd(risk, 0)} at risk` : "add a bracket with a stop"}</span></label> : null}
        {by === "shares" ? <label>Shares<input inputMode="numeric" value={f.qty} onChange={(e) => { set({ qty: e.target.value }); }} />
          {held ? <button type="button" className="link small" onClick={() => set({ qty: String(Math.abs(held)) })}>all {Math.abs(held)}</button> : null}</label> : null}
        <label>Type<select value={f.type} onChange={(e) => set({ type: e.target.value as OrderType })}>{TYPES.map(([t, l]) => <option key={t} value={t}>{l}</option>)}</select></label>
        {f.type === "limit" || f.type === "stop_limit" || f.type === "oco" ? <label>{f.type === "oco" ? "Target" : "Limit"}<input inputMode="decimal" value={f.limit} placeholder={px(buying ? quote?.ask : quote?.bid)} onChange={(e) => set({ limit: e.target.value })} /></label> : null}
        {f.type === "stop" || f.type === "stop_limit" || f.type === "oco" ? <label>Stop<input inputMode="decimal" value={f.stop} onChange={(e) => set({ stop: e.target.value })} /></label> : null}
        {f.type === "trailing_stop" ? <>
          <label>Trail<input inputMode="decimal" value={f.trail} onChange={(e) => set({ trail: e.target.value })} /></label>
          <label>Trail in<select value={f.trail_unit} onChange={(e) => set({ trail_unit: e.target.value as Form["trail_unit"] })}><option value="percent">%</option><option value="value">$</option></select></label>
        </> : null}
        <label>Good for<select value={f.tif} onChange={(e) => set({ tif: e.target.value as Form["tif"] })}><option value="day">Day</option><option value="gtc">Until cancelled</option><option value="close">At the close</option></select></label>
        <label className="check"><input type="checkbox" checked={f.ext} onChange={(e) => set({ ext: e.target.checked })} />Extended hours</label>
      </div>
      {opening ? (
        <div className="bracket">
          <label className="check"><input type="checkbox" checked={f.bracket} onChange={(e) => set({ bracket: e.target.checked })} />Bracket: attach a stop and / or target</label>
          {f.bracket ? (
            <div className="grid2">
              <label>Stop<input inputMode="decimal" value={f.b_stop} onChange={(e) => set({ b_stop: e.target.value })} /></label>
              <label title="Up to three, separated by commas. The size is split across them.">Targets<input value={f.b_target} placeholder="one to three prices" onChange={(e) => set({ b_target: e.target.value })} /></label>
              <div className="row gap wrap small span2">
                <span className="muted">Stop at</span>
                {dayLow ? <button type="button" className="chip" onClick={() => set({ b_stop: String(dayLow) })}>day's {f.side === "buy" ? "low" : "high"} {px(dayLow)}</button> : null}
                {atrStop ? <button type="button" className="chip" onClick={() => set({ b_stop: String(atrStop) })}>1 ATR {px(atrStop)}</button> : null}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
      <dl className="numbers">
        <div><dt>Order total</dt><dd>{usd(total)}</dd></div>
        <div><dt>Cash after</dt><dd>{usd(cashAfter)}</dd></div>
        <div><dt>Loss at stop</dt><dd>{loss != null ? usd(loss) : "no stop"}</dd></div>
        <div><dt>Stop distance</dt><dd>{dist != null ? pct(dist) : "—"}</dd></div>
      </dl>
      <button type="button" className={`btn primary full ${buying ? "" : "sellish"}`} onClick={() => { const b = body(); if (b) desk.propose(() => api.preview(b)); }}>
        Preview {f.side.replace(/_/g, " ")} {n || ""} {symbol}
      </button>
    </div>
  );
}
